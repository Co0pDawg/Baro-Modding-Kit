<#
.SYNOPSIS
Fetch Steamworks.NET (Standalone release 2025.165.0, Windows x64) into the uploader's lib folder.

.DESCRIPTION
Downloads Steamworks.NET-Standalone_2025.165.0.zip from the Steamworks.NET GitHub release, checks it
against the pinned SHA-256, and copies Windows-x64/Steamworks.NET.dll and Windows-x64/steam_api64.dll
into ../uploader/lib (gitignored). Valve's and Steamworks.NET's binaries are never committed to the kit.
Targets PowerShell 7 (pwsh) and Windows PowerShell 5.1.

.PARAMETER Destination
Folder to copy the two DLLs into. Default: ../uploader/lib beside this script.

.PARAMETER ZipPath
Use a zip you already downloaded instead of downloading it. It is checked against the same hash.

.PARAMETER Force
Replace DLLs already in the destination.

.EXAMPLE
pwsh -NoProfile -File setup_steamworks.ps1
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateNotNullOrEmpty()]
    [string]$Destination = (Join-Path $PSScriptRoot "../uploader/lib"),
    [string]$ZipPath = "",
    [switch]$Force
)
Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

$version = "2025.165.0"
$url = "https://github.com/rlabrecque/Steamworks.NET/releases/download/$version/Steamworks.NET-Standalone_$version.zip"
$expectedSha256 = "9B86DDA48B257013A350C8FEA87EDF3AB3F6F8FD6A812563FDDEC73FB1189FEE"
$files = @("Steamworks.NET.dll", "steam_api64.dll")

$work = Join-Path ([System.IO.Path]::GetTempPath()) ("steamworks-net-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
try {
    if ($ZipPath) {
        $zip = $ZipPath
    }
    else {
        $zip = Join-Path $work "Steamworks.NET-Standalone.zip"
        Write-Verbose "Downloading $url"
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -ErrorAction Stop
    }
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
    if ($hash -ne $expectedSha256) {
        throw "Steamworks.NET zip hash mismatch: expected $expectedSha256, got $hash. Nothing was installed."
    }
    $unpacked = Join-Path $work "unpacked"
    Expand-Archive -LiteralPath $zip -DestinationPath $unpacked -ErrorAction Stop
    $sources = foreach ($name in $files) {
        $found = @(Get-ChildItem -LiteralPath $unpacked -Recurse -File -Filter $name -ErrorAction Stop |
            Where-Object { $_.Directory.Name -eq "Windows-x64" })
        if ($found.Count -ne 1) {
            throw "Expected one Windows-x64/$name in the zip, found $($found.Count)."
        }
        $found[0]
    }
    New-Item -ItemType Directory -Path $Destination -Force -ErrorAction Stop | Out-Null
    foreach ($source in $sources) {
        $target = Join-Path -Path $Destination -ChildPath $source.Name
        if ((Test-Path -LiteralPath $target) -and -not $Force) {
            $sourceHash = (Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256 -ErrorAction Stop).Hash
            $targetHash = (Get-FileHash -LiteralPath $target -Algorithm SHA256 -ErrorAction Stop).Hash
            if ($targetHash -ne $sourceHash) {
                Write-Warning "$target differs from Steamworks.NET $version (pass -Force to replace it)"
            }
            else {
                Write-Output "kept $target (matches Steamworks.NET $version)"
            }
            continue
        }
        if ($PSCmdlet.ShouldProcess($target, "Copy $($source.Name)")) {
            Copy-Item -LiteralPath $source.FullName -Destination $target -Force -ErrorAction Stop
            Write-Output "installed $target"
        }
    }
}
finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
