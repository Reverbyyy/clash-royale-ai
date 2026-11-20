[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [string] $ReaderRoot,
    [string] $Serial = 'emulator-5554',
    [string] $Package = 'com.supercell.clashroyale',
    [string] $AdbPath = 'adb',
    [int] $Duration = 0,
    [int] $IntervalMs = 100,
    [string] $Log = 'captures/native_entity_stream.jsonl'
)

$ErrorActionPreference = 'Stop'
$capture = Join-Path $ReaderRoot 'x86_64/tools/capture_native_entity_stream.py'
$helper = Join-Path $ReaderRoot 'x86_64/runtime/cr-arm-entity-stream-x86_64'
if (-not (Test-Path -LiteralPath $capture)) { throw "Reader capture script not found: $capture" }
if (-not (Test-Path -LiteralPath $helper)) { throw "Reader helper not found: $helper" }

$adbFull = (Get-Command $AdbPath -ErrorAction SilentlyContinue).Source
if (-not $adbFull -and (Test-Path -LiteralPath $AdbPath)) { $adbFull = (Resolve-Path -LiteralPath $AdbPath).Path }
if (-not $adbFull) { throw "ADB not found: $AdbPath" }

$uid = (& $adbFull '-s' $Serial 'shell' 'id' '-u').Trim()
if ($LASTEXITCODE -ne 0 -or $uid -ne '0') { throw "MuMu ADB must be root; reported uid=$uid" }
$version = (& $adbFull '-s' $Serial 'shell' 'dumpsys' 'package' $Package | Select-String 'versionCode=' | Select-Object -First 1).ToString()
if ($version -notmatch '160635013') {
    Write-Warning "This reader profile is historical; observed package metadata: $version"
}

$env:PATH = "$(Split-Path $adbFull);$env:PATH"
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { throw 'Python was not found on PATH.' }
$args = @($capture, '--serial', $Serial, '--package', $Package, '--interval-ms', $IntervalMs, '--headless', '--log', $Log)
if ($Duration -gt 0) { $args += @('--duration', $Duration) }
& $python @args
exit $LASTEXITCODE
