<#
.SYNOPSIS
Checks that the engine names a Lua mod's test stubs use exist in the installed game.
.DESCRIPTION
PowerShell 7. Reads the metadata of Barotrauma.dll and of the game's own assemblies it references with the
game's copy of Mono.Cecil. Every file is read into memory first: no game code runs and no file stays locked.

It proves names and enum numbers only, not what a member does or how a collection reaches Lua. LuaCs's own
API (Hook, Timer, Game) and DLC types are not in these files, so leave them out of the list.

A member that is found but is private, protected or internal gets a NOT PUBLIC line and does not change the
exit code: Lua reaches it only after LuaUserData makes it accessible.

Exit code: 0 every name was found, 1 something is missing, 2 the check could not be done (no game folder or
DLL, an empty or malformed members file, a name that may be in a file that is not there).
.PARAMETER Members
A text file with one name per line, as `run_tests.lua --engine-members <file>` writes it:
Full.Type.Name<TAB>Member, or Full.Type.Name<TAB>EnumValue<TAB>number. A member is a field, property, method,
event or nested type, inherited ones included. Write a nested type as Outer+Nested.
.PARAMETER GameDir
The Barotrauma folder. Defaults to the BAROTRAUMA_DIR environment variable.
.PARAMETER Server
Check DedicatedServer.dll instead of Barotrauma.dll.
.EXAMPLE
pwsh -NoProfile -File check_engine.ps1 -Members engine-members.txt -Verbose
Also prints the visibility and C# type of each member it found.
#>
[CmdletBinding()]
param(
    [string]$Members,
    [string]$GameDir = $env:BAROTRAUMA_DIR,
    [switch]$Server
)
Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

# Assembly name -> its main module, or $null when the game folder does not have it.
$script:modules = @{}

function Read-MemberClaim {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Path)
    $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $number = 0
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $number++
        if (-not $line.Trim()) { continue }
        $parts = @($line.Split("`t"))
        $value = [decimal]0
        $isEnum = $parts.Count -eq 3
        if ($parts.Count -notin 2, 3 -or $parts -contains "" -or ($isEnum -and -not [decimal]::TryParse(
                    $parts[2], [System.Globalization.NumberStyles]::Float, [cultureinfo]::InvariantCulture, [ref]$value))) {
            throw "$Path line ${number} is not Type<TAB>Member or Type<TAB>EnumValue<TAB>number: $line"
        }
        # A stub with a space in a name would not work in game either, so it is not corrected here.
        if (@($parts | Where-Object { $_ -cne $_.Trim() }).Count -gt 0) {
            throw "$Path line ${number} has a space around a name: '$line'"
        }
        if ($seen.Add($parts -join "`t")) {
            [pscustomobject]@{ Type = $parts[0]; Member = $parts[1]; Value = $(if ($isEnum) { $value }) }
        }
    }
    if ($seen.Count -eq 0) { throw "$Path names nothing to check" }
}

function Get-GameModule {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Name)
    if (-not $script:modules.ContainsKey($Name)) {
        $path = Join-Path $GameDir "$Name.dll"
        $script:modules[$Name] = $null
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $stream = [System.IO.MemoryStream]::new([System.IO.File]::ReadAllBytes($path))
            $script:modules[$Name] = [Mono.Cecil.ModuleDefinition]::ReadModule($stream)
        }
    }
    $script:modules[$Name]
}

# The definition of a type by assembly and full name, through type forwarders; nothing when it is not there.
function Find-GameType {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Assembly, [Parameter(Mandatory)][string]$FullName)
    $module = Get-GameModule -Name $Assembly
    if ($null -eq $module) { return }
    $type = $module.GetType($FullName)
    if ($null -ne $type) { return $type }
    foreach ($exported in $module.ExportedTypes) {
        if ($exported.FullName -ceq $FullName -and $exported.Scope.Name -ne $Assembly) {
            return Find-GameType -Assembly $exported.Scope.Name -FullName $FullName
        }
    }
}

# The type itself, then everything it inherits members from. A base that cannot be read comes out as its name.
function Get-TypeLineage {
    [CmdletBinding()]
    param([Parameter(Mandatory)][object]$Type)
    $Type
    $parents = @($Type.BaseType)
    if ($Type.IsInterface) { $parents = @($Type.Interfaces | ForEach-Object { $_.InterfaceType }) }
    foreach ($parent in $parents) {
        if ($null -eq $parent) { continue }
        $definition = $parent.GetElementType()
        if ($definition -isnot [Mono.Cecil.TypeDefinition]) {
            $definition = Find-GameType -Assembly $definition.Scope.Name -FullName $definition.FullName
        }
        if ($null -eq $definition) { $parent.FullName } else { Get-TypeLineage -Type $definition }
    }
}

function Get-TypeMember {
    [CmdletBinding()]
    param([Parameter(Mandatory)][object]$Type)
    $Type.Fields; $Type.Properties; $Type.Methods; $Type.Events; $Type.NestedTypes
}

# How C# declares the member; a property or event is as visible as its most visible accessor.
function Get-MemberVisibility {
    [CmdletBinding()]
    [OutputType([string])]
    param([Parameter(Mandatory)][object]$Member)
    if ($Member -is [Mono.Cecil.TypeDefinition]) {
        if ($Member.IsNestedPublic) { return "public" }
        if ($Member.IsNestedFamilyOrAssembly) { return "protected internal" }
        if ($Member.IsNestedFamily) { return "protected" }
        if ($Member.IsNestedAssembly) { return "internal" }
        if ($Member.IsNestedFamilyAndAssembly) { return "private protected" }
        return "private"
    }
    $accessors = @(
        if ($Member -is [Mono.Cecil.PropertyDefinition]) { $Member.GetMethod; $Member.SetMethod }
        elseif ($Member -is [Mono.Cecil.EventDefinition]) { $Member.AddMethod }
        else { $Member }
    ) | Where-Object { $null -ne $_ }
    if ($accessors.IsPublic -contains $true) { return "public" }
    if ($accessors.IsFamilyOrAssembly -contains $true) { return "protected internal" }
    if ($accessors.IsFamily -contains $true) { return "protected" }
    if ($accessors.IsAssembly -contains $true) { return "internal" }
    if ($accessors.IsFamilyAndAssembly -contains $true) { return "private protected" }
    return "private"
}

function Format-GameMember {
    [CmdletBinding()]
    [OutputType([string])]
    param([Parameter(Mandatory)][object]$Member)
    switch ($Member) {
        { $_ -is [Mono.Cecil.FieldDefinition] } { return "field $($_.FieldType.FullName)" }
        { $_ -is [Mono.Cecil.PropertyDefinition] } { return "property $($_.PropertyType.FullName)" }
        { $_ -is [Mono.Cecil.EventDefinition] } { return "event $($_.EventType.FullName)" }
        { $_ -is [Mono.Cecil.TypeDefinition] } { return "nested type $($_.FullName)" }
        default {
            $parameters = $_.Parameters | ForEach-Object { "$($_.ParameterType.FullName) $($_.Name)" }
            return "method $($_.ReturnType.FullName) ($($parameters -join ', '))"
        }
    }
}

function Get-LetterPair {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Text)
    $lower = $Text.ToLowerInvariant()
    for ($i = 0; $i -lt $lower.Length - 1; $i++) { $lower.Substring($i, 2) }
}

# " (close: A, B, C)" for the up to three names that share most letter pairs with the wanted one.
function Format-CloseName {
    [CmdletBinding()]
    [OutputType([string])]
    param([Parameter(Mandatory)][string]$Name, [string[]]$Candidate = @())
    $last = { param($full) $full.Substring($full.LastIndexOfAny([char[]]"./+") + 1) }
    $wanted = [System.Collections.Generic.HashSet[string]]::new([string[]]@(Get-LetterPair -Text (& $last $Name)))
    $close = foreach ($other in $Candidate | Sort-Object -CaseSensitive -Unique) {
        $pairs = [System.Collections.Generic.HashSet[string]]::new([string[]]@(Get-LetterPair -Text (& $last $other)))
        $total = $wanted.Count + $pairs.Count
        $pairs.IntersectWith($wanted)
        if ($pairs.Count -gt 0 -and 2 * $pairs.Count / $total -ge 0.5) {
            [pscustomobject]@{ Name = $other.Replace("/", "+"); Score = 2 * $pairs.Count / $total }
        }
    }
    $best = @($close | Sort-Object -Property @{ Expression = "Score"; Descending = $true }, Name | Select-Object -First 3)
    if ($best.Count -gt 0) { " (close: $($best.Name -join ', '))" } else { "" }
}

try {
    if (-not $Members) { throw "name the file to check with -Members <file>" }
    if (-not (Test-Path -LiteralPath $Members -PathType Leaf)) { throw "members file not found: $Members" }
    $claims = @(Read-MemberClaim -Path (Resolve-Path -LiteralPath $Members).ProviderPath)
    if (-not $GameDir) { throw "no game folder: pass -GameDir <Barotrauma folder> or set BAROTRAUMA_DIR" }
    $mainName = if ($Server) { "DedicatedServer" } else { "Barotrauma" }
    foreach ($file in "$mainName.dll", "Mono.Cecil.dll") {
        if (-not (Test-Path -LiteralPath (Join-Path $GameDir $file) -PathType Leaf)) { throw "$file not found in $GameDir" }
    }
    $GameDir = (Resolve-Path -LiteralPath $GameDir).ProviderPath
    [void][System.Reflection.Assembly]::Load([System.IO.File]::ReadAllBytes((Join-Path $GameDir "Mono.Cecil.dll")))

    $main = Get-GameModule -Name $mainName
    Write-Output "game version $($main.Assembly.Name.Version) ($mainName.dll)"
    $own = @($mainName) + @($main.AssemblyReferences.Name | Where-Object { $_ -notmatch '^(System|Microsoft)(\.|$)|^(mscorlib|netstandard)$' })
    $absent = @($own | Where-Object { $null -eq (Get-GameModule -Name $_) })

    $missing = 0
    $unchecked = 0
    foreach ($claim in $claims) {
        $label = "$($claim.Type) $($claim.Member)"
        $fullName = $claim.Type.Replace("+", "/")
        $type = $null
        foreach ($assembly in $own) {
            $type = Find-GameType -Assembly $assembly -FullName $fullName
            if ($null -ne $type) { break }
        }
        if ($null -eq $type) {
            if ($absent.Count -gt 0) {
                $unchecked++
                Write-Output "UNCHECKED ${label}: no such type in the files read, but not in the folder: $($absent -join ', ')"
                continue
            }
            $missing++
            $names = foreach ($assembly in $own) {
                (Get-GameModule -Name $assembly).GetTypes().FullName | Where-Object { -not $_.Contains("<") }
            }
            Write-Output "MISSING ${label}: no such type$(Format-CloseName -Name $fullName -Candidate $names)"
            continue
        }

        $names = [System.Collections.Generic.List[string]]::new()
        $found = @()
        $unread = @()
        foreach ($level in Get-TypeLineage -Type $type) {
            if ($level -is [string]) { $unread += $level; continue }
            $here = @(Get-TypeMember -Type $level)
            $found = @($here | Where-Object { $_.Name -ceq $claim.Member })
            if ($found.Count -gt 0) { break }
            foreach ($member in $here) {
                if ($member.Name -notmatch '^(get_|set_|add_|remove_|\.)|<') { $names.Add($member.Name) }
            }
        }

        if ($found.Count -eq 0) {
            if ($unread.Count -gt 0) {
                $unchecked++
                Write-Output "UNCHECKED ${label}: not in the type itself, and its base $($unread -join ', ') cannot be read"
                continue
            }
            $missing++
            Write-Output "MISSING ${label}: no such member$(Format-CloseName -Name $claim.Member -Candidate $names)"
        }
        elseif ($null -ne $claim.Value) {
            $actual = if ($type.IsEnum -and $found[0] -is [Mono.Cecil.FieldDefinition]) { $found[0].Constant }
            if ($null -eq $actual) {
                $missing++
                Write-Output "MISSING $label = $($claim.Value): not an enum value"
            }
            elseif ([decimal]$actual -ne $claim.Value) {
                $missing++
                Write-Output "MISSING $label = $($claim.Value): the game has $actual"
            }
            else { Write-Verbose "$label = $actual" }
        }
        else {
            $visibility = @($found | ForEach-Object { Get-MemberVisibility -Member $_ })
            for ($i = 0; $i -lt $found.Count; $i++) {
                Write-Verbose "${label}: $($visibility[$i]) $(Format-GameMember -Member $found[$i])"
            }
            if ($visibility -notcontains "public") {
                Write-Output "NOT PUBLIC ${label}: $(@($visibility | Select-Object -Unique) -join ', ')"
            }
        }
    }
    Write-Output "$($claims.Count) names checked, $missing missing$(if ($unchecked) { ", $unchecked could not be checked" })"
}
catch {
    [Console]::Error.WriteLine("check_engine: $($_.Exception.Message)")
    exit 2
}
if ($missing) { exit 1 }
if ($unchecked) { exit 2 }
exit 0
