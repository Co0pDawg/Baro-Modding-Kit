# Runs a Lua test script on MoonSharp, the Lua interpreter LuaCs uses in the game, instead of reference Lua.
# PowerShell 7:
#   pwsh -NoProfile -File run_moonsharp.ps1 -Script <tests/run_tests.lua> [-Dll <path to MoonSharp.Interpreter.dll>]
# -Script defaults to ../templates/run_tests.lua beside this file (the kit's own skeleton).
# Without -Dll it uses the copy inside the installed "Lua For Barotrauma" Workshop item (id 2559634234): first
# the Steam Workshop content folder, then the game's own copy under
# %LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma\WorkshopMods\Installed.
# The script sees arg[0] (its own path) and may end with os.exit(<code>). As in reference Lua, os.exit ends the
# run at once, even inside a pcall.
# Exit code: 0 when every test passes, 1 when a test fails or the script raises, 2 when the DLL or script is missing.
param(
    [string]$Dll,
    [string]$Script = (Join-Path $PSScriptRoot "../templates/run_tests.lua")
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Script -PathType Leaf)) {
    Write-Error "Test script not found: $Script" -ErrorAction Continue
    exit 2
}

function Find-MoonSharpDll {
    $relative = "2559634234/Windows/Client/MoonSharp.Interpreter.dll"
    $roots = @()
    $steam = (Get-ItemProperty -Path "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
    if ($steam) {
        $roots += $steam
        $vdf = Join-Path $steam "steamapps/libraryfolders.vdf"
        if (Test-Path $vdf) {
            foreach ($line in Get-Content $vdf) {
                if ($line -match '"path"\s+"(.+)"') { $roots += $Matches[1].Replace("\\", "\") }
            }
        }
    }
    foreach ($root in $roots) {
        $candidate = Join-Path $root "steamapps/workshop/content/602960/$relative"
        if (Test-Path $candidate) { return $candidate }
    }
    if ($env:LOCALAPPDATA) {
        $candidate = Join-Path $env:LOCALAPPDATA "Daedalic Entertainment GmbH/Barotrauma/WorkshopMods/Installed/$relative"
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

if (-not $Dll) { $Dll = Find-MoonSharpDll }
if (-not $Dll -or -not (Test-Path $Dll)) {
    Write-Error "MoonSharp.Interpreter.dll not found. Install Lua For Barotrauma, or pass -Dll <path>." -ErrorAction Continue
    exit 2
}

Add-Type -Path $Dll
$scriptPath = (Resolve-Path -LiteralPath $Script).Path.Replace("\", "/")

$lua = [MoonSharp.Interpreter.Script]::new([MoonSharp.Interpreter.CoreModules]::Preset_Complete)
$lua.Options.DebugPrint = [Action[string]] { param($text) [Console]::Out.WriteLine($text) }

# The tests read arg[0] to find the mod, and end with os.exit(1) on a failure. os.exit leaves the process
# directly: an exception would be caught by a pcall around it, and the script would run on.
$argTable = [MoonSharp.Interpreter.Table]::new($lua)
$argTable.Set([MoonSharp.Interpreter.DynValue]::NewNumber(0), [MoonSharp.Interpreter.DynValue]::NewString($scriptPath))
$lua.Globals.Set("arg", [MoonSharp.Interpreter.DynValue]::NewTable($argTable))
$osTable = $lua.Globals.Get("os").Table
$osTable.Set("exit", [MoonSharp.Interpreter.DynValue]::NewCallback(
    [Func[MoonSharp.Interpreter.ScriptExecutionContext, MoonSharp.Interpreter.CallbackArguments, MoonSharp.Interpreter.DynValue]] {
        param($context, $arguments)
        $value = $arguments.RawGet(0, $true)
        # Lua's os.exit: a number is the status, false is failure, true or no argument is success.
        $code = if ($null -eq $value -or $value.Type -eq [MoonSharp.Interpreter.DataType]::Nil -or $value.Type -eq [MoonSharp.Interpreter.DataType]::Void) { 0 }
            elseif ($value.Type -eq [MoonSharp.Interpreter.DataType]::Number) { [int]$value.Number }
            elseif ($value.Type -eq [MoonSharp.Interpreter.DataType]::Boolean) { if ($value.Boolean) { 0 } else { 1 } }
            else { 1 }
        [Console]::Out.Flush()
        [Console]::Error.Flush()
        [Environment]::Exit($code)
    }))

try {
    [void]$lua.DoFile($scriptPath)
}
catch {
    $inner = $_.Exception
    while ($inner.InnerException) { $inner = $inner.InnerException }
    $message = if ($inner.PSObject.Properties["DecoratedMessage"] -and $inner.DecoratedMessage) { $inner.DecoratedMessage } else { $inner.Message }
    [Console]::Error.WriteLine("MoonSharp error: $message")
    exit 1
}
exit 0
