<#
.SYNOPSIS
Builds the folder the game would install from one Workshop download, in a new folder of its own.

.DESCRIPTION
Mirrors SteamManager.Workshop.InstallMod and CopyDirectory of Barotrauma 1.15.41.0: names that start with a dot are
skipped, every .xml file is loaded and saved again through .NET (which changes its bytes), and the attributes of
filelist.xml are written anew. modlist.py runs it for `update --yes`; it needs PowerShell 7 (pwsh).
Exit code: 0 when the folder was built, 1 with the reason on stderr when it was not.

.PARAMETER Source
The mod's folder in Steam's Workshop content folder.

.PARAMETER Destination
The folder to build. It must not exist yet.

.PARAMETER Id
The Workshop id.

.PARAMETER InstallTime
The latest update time Steam gives for the item, in Unix seconds. The game compares it with later updates.

.PARAMETER GameVersion
The gameversion of the download, or the game's own version when the download names none.

.PARAMETER InstalledFilelist
The filelist.xml of the copy that is installed now, which decides whether altnames is written.

.EXAMPLE
pwsh -NoProfile -File build_install.ps1 -Source D:\content\602960\123 -Destination D:\staging\123 -Id 123 -InstallTime 1797960731 -GameVersion 1.15.41.0 -InstalledFilelist D:\Installed\123\filelist.xml
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$Source,
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$Destination,
    [Parameter(Mandatory)][ValidatePattern('^[0-9]+\z')][string]$Id,
    [Parameter(Mandatory)][ValidatePattern('^[0-9]+\z')][string]$InstallTime,
    [Parameter(Mandatory)][version]$GameVersion,
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$InstalledFilelist
)
Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Xml.Linq

# The same settings as the game's XMLExtensions.ReaderSettings.
$readerSettings = [System.Xml.XmlReaderSettings]::new()
$readerSettings.DtdProcessing = 'Prohibit'
$readerSettings.XmlResolver = $null
$readerSettings.IgnoreWhitespace = $true

function Import-GameXml {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Path)
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $reader = [System.Xml.XmlReader]::Create($stream, $readerSettings)
        try { return [System.Xml.Linq.XDocument]::Load($reader) }
        finally { $reader.Dispose() }
    }
    catch {
        # The game takes a file it cannot parse as it is, and so does Copy-GameFolder.
        Write-Verbose "not readable as XML: ${Path}: $($_.Exception.Message)"
        return $null
    }
    finally { $stream.Dispose() }
}

function Copy-GameFolder {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$From, [Parameter(Mandatory)][string]$To)
    [void][System.IO.Directory]::CreateDirectory($To)
    foreach ($file in [System.IO.Directory]::GetFiles($From)) {
        $name = [System.IO.Path]::GetFileName($file)
        if ($name.StartsWith('.')) { continue }
        $target = [System.IO.Path]::Combine($To, $name)
        $document = $null
        if ([System.IO.Path]::GetExtension($file) -ieq '.xml') { $document = Import-GameXml -Path $file }
        if ($document) { $document.Save($target) }
        else { [System.IO.File]::Copy($file, $target, $true) }
    }
    foreach ($folder in [System.IO.Directory]::GetDirectories($From)) {
        $name = [System.IO.Path]::GetFileName($folder)
        if ($name.StartsWith('.')) { continue }
        Copy-GameFolder -From $folder -To ([System.IO.Path]::Combine($To, $name))
    }
}

function Get-RootAttribute {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][System.Xml.Linq.XElement]$Root,
        [Parameter(Mandatory)][string]$Name,
        [string]$Default = ''
    )
    foreach ($attribute in $Root.Attributes()) {
        if ($attribute.Name.LocalName -ieq $Name -and $attribute.Value) { return $attribute.Value }
    }
    return $Default
}

try {
    if (Test-Path -LiteralPath $Destination) { throw "$Destination already exists" }
    if ($GameVersion -lt [version]'0.18.3.0') { throw "gameversion $GameVersion needs the game's old path fixes" }
    $sourceList = Import-GameXml -Path ([System.IO.Path]::Combine($Source, 'filelist.xml'))
    if (-not $sourceList) { throw 'the filelist.xml of the download cannot be read' }
    $sourceRoot = $sourceList.Root
    $modName = (Get-RootAttribute -Root $sourceRoot -Name 'name').Trim()
    if (-not $modName) { throw 'the filelist.xml of the download has no name' }

    Copy-GameFolder -From $Source -To $Destination

    $attributes = [ordered]@{
        name            = $modName
        steamworkshopid = $Id
        corepackage     = ((Get-RootAttribute -Root $sourceRoot -Name 'corepackage').Trim() -ieq 'true') ? 'true' : 'false'
        modversion      = Get-RootAttribute -Root $sourceRoot -Name 'modversion' -Default '1.0.0'
        gameversion     = $GameVersion.ToString()
        installtime     = $InstallTime
    }
    # The game writes altnames when the mod's name differs from its Workshop title. The title is not on disk, so
    # this follows what the game decided for the installed copy.
    $installedList = Import-GameXml -Path $InstalledFilelist
    if ($installedList -and $installedList.Root.Attribute('altnames')) {
        $parts = (Get-RootAttribute -Root $sourceRoot -Name 'path').Replace('\', '/').Split('/')
        $attributes['altnames'] = ($parts.Length -gt 1 -and $parts[0] -ceq 'Mods') ? $parts[1] : $modName
    }
    $expectedHash = Get-RootAttribute -Root $sourceRoot -Name 'expectedhash'
    if ($expectedHash) { $attributes['expectedhash'] = $expectedHash }

    $targetList = [System.IO.Path]::Combine($Destination, 'filelist.xml')
    $document = Import-GameXml -Path $targetList
    $document.Root.RemoveAttributes()
    foreach ($key in $attributes.Keys) { $document.Root.SetAttributeValue($key, $attributes[$key]) }
    $document.Save($targetList)
}
catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
exit 0
