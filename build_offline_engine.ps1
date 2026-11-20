param(
    [string]$InputApk = "",
    [string]$OutputApk = "",
    [int]$EngineCount = 0,
    [ValidateSet("15.535.13", "16.635.1", "16.635.13")]
    [string]$TargetBuild = "15.535.13"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "native_runner/local_config.ps1")
if (-not $PSBoundParameters.ContainsKey("TargetBuild")) { $TargetBuild = Get-LocalSetting "CR_TARGET_BUILD" "15.535.13" }
if (-not $InputApk) { $InputApk = Get-LocalSetting "CR_INPUT_APK" }
if (-not $OutputApk) { $OutputApk = Get-LocalSetting "CR_OUTPUT_APK" (Join-Path $PSScriptRoot "build/cr-ai-offline.apk") }
if (-not $EngineCount) { $EngineCount = Get-LocalSetting "CR_BUILD_ENGINE_COUNT" "1" }
$python = Get-LocalSetting "CR_PYTHON" "python"
$java = Get-LocalSetting "CR_JAVA"
$buildTools = Get-LocalSetting "CR_BUILD_TOOLS"
$keytool = Get-LocalSetting "CR_KEYTOOL"
$ndk = Get-LocalSetting "CR_NDK_ROOT"
foreach ($required in @($InputApk, $java, $buildTools, $keytool, $ndk)) {
    if (-not $required -or -not (Test-Path -LiteralPath $required)) { throw "Missing build input/tool: '$required'. Configure .env using .env.example." }
}
$InputApk = (Resolve-Path -LiteralPath $InputApk).Path
$OutputApk = [IO.Path]::GetFullPath($OutputApk)
if ($InputApk -eq $OutputApk) { throw "OutputApk must not overwrite the user-provided original APK." }
$work = Join-Path $PSScriptRoot ("build/work-" + [Guid]::NewGuid().ToString("N"))
$decoded = Join-Path $work "decoded"
$splitDir = Join-Path $work "original-splits"
$patchedBase = Join-Path $work "patched-base.apk"
$probe = Get-LocalSetting "CR_PROBE" (Join-Path $PSScriptRoot "native_runner/probe/out/libcrprobe.so")
$builder = Join-Path $PSScriptRoot "native_runner/offline_build.py"
New-Item -ItemType Directory -Force -Path $work | Out-Null

# A target build that is not yet promoted to supported_engine.json (the 16.635.1
# port) pins its engine payload in docs/native/<build>/build.json instead.
$targetBuildFile = Join-Path $PSScriptRoot "docs/native/$TargetBuild/build.json"
$libgSha256 = ""
if (Test-Path -LiteralPath $targetBuildFile -PathType Leaf) {
    $libgSha256 = (Get-Content -LiteralPath $targetBuildFile -Raw | ConvertFrom-Json).libg_sha256
}
$checkInput = @($builder, "check-input", "--input-apk", $InputApk)
if ($libgSha256) { $checkInput += @("--libg-sha256", $libgSha256) }

Write-Host "[1/4] Verify the user-provided original APK ($TargetBuild)"
$inputReport = & $python @checkInput
if ($LASTEXITCODE -ne 0) { throw "Original APK verification failed." }
$inputBundle = ($inputReport -join "`n") | ConvertFrom-Json
if ($inputBundle.package -and $inputBundle.package -ne (Get-Content $targetBuildFile -Raw | ConvertFrom-Json).package) {
    throw "Input bundle package does not match $TargetBuild."
}
$targetMetadata = Get-Content $targetBuildFile -Raw | ConvertFrom-Json
if ($inputBundle.version_code -and [string]$inputBundle.version_code -ne [string]$targetMetadata.apk_version_code) {
    throw "Input bundle version code does not match $TargetBuild."
}
$bundleManifest = $null
if ([IO.Path]::GetExtension($InputApk) -ieq ".xapk") {
    $extract = @($builder, "extract-splits", "--input", $InputApk, "--destination", $splitDir)
    $splitReport = & $python @extract
    if ($LASTEXITCODE -ne 0) { throw "Could not extract the input XAPK splits." }
    $splitInfo = (($splitReport -join "`n") | ConvertFrom-Json).splits
    $baseSplit = $splitInfo | Where-Object id -eq "base" | Select-Object -First 1
    if (-not $baseSplit) { throw "XAPK has no base split." }
    $decodeInput = Join-Path $splitDir $baseSplit.file
    $bundleManifest = $InputApk
} else {
    $decodeInput = $InputApk
}

Write-Host "[2/4] Build the native probe from source ($TargetBuild)"
& (Join-Path $PSScriptRoot "native_runner/probe/build_probe.ps1") -NdkRoot $ndk -Output $probe -TargetBuild $TargetBuild
if ($LASTEXITCODE -ne 0) { throw "Native probe compilation failed." }

Write-Host "[3/4] Decode, patch, build and sign locally"
$apktool = Join-Path $PSScriptRoot "native_runner/probe/out/tools/apktool_2.12.1.jar"
New-Item -ItemType Directory -Force -Path (Split-Path $apktool) | Out-Null
if (-not (Test-Path -LiteralPath $apktool)) {
    Invoke-WebRequest -Uri "https://github.com/iBotPeaches/Apktool/releases/download/v2.12.1/apktool_2.12.1.jar" -OutFile $apktool
}
if ((Get-FileHash -LiteralPath $apktool -Algorithm SHA256).Hash.ToLowerInvariant() -ne "66cf4524a4a45a7f56567d08b2c9b6ec237bcdd78cee69fd4a59c8a0243aeafa") {
    throw "Apktool SHA-256 mismatch."
}
& $java -jar $apktool decode $decodeInput --output $decoded
if ($LASTEXITCODE -ne 0) { throw "Pristine APK decode failed." }
$abi = $targetMetadata.abi
if ($bundleManifest) {
    $engineSplit = $splitInfo | Where-Object { $_.file -match ([regex]::Escape($abi.Replace('-', '_'))) } | Select-Object -First 1
    if (-not $engineSplit) { throw "XAPK has no $abi native split." }
    $nativeLib = Join-Path $decoded ("lib\{0}\libg.so" -f $abi)
    New-Item -ItemType Directory -Force -Path (Split-Path $nativeLib) | Out-Null
    & $python -c "import zipfile,sys,pathlib; z=zipfile.ZipFile(sys.argv[1]); pathlib.Path(sys.argv[2]).write_bytes(z.read(sys.argv[3]))" `
        (Join-Path $splitDir $engineSplit.file) $nativeLib ("lib/{0}/libg.so" -f $abi)
    if ($LASTEXITCODE -ne 0) { throw "Could not extract libg.so from $abi split." }
}
& (Join-Path $PSScriptRoot "native_runner/build_engine_cluster_apk.ps1") `
    -DecodedApk $decoded -Probe $probe -OutputApk $(if ($bundleManifest) { $patchedBase } else { $OutputApk }) -EngineCount $EngineCount `
    -Java $java -Keytool $keytool `
    -BuildTools $buildTools -Python $python `
    -Package $inputBundle.package -Abi $abi
if ($bundleManifest) {
    $clusterDir = Join-Path $PSScriptRoot "native_runner/probe/out/engine-cluster-apk"
    $keystore = Join-Path $PSScriptRoot "native_runner/probe/crprobe-cluster.keystore"
    $password = ([IO.File]::ReadAllText("$keystore.pass")).Trim()
    $zipalign = Join-Path $buildTools "zipalign.exe"
    $apksigner = Join-Path $buildTools "apksigner.bat"
    $signedSplits = @()
    foreach ($split in $splitInfo) {
        if ($split.id -eq "base") { $signedSplits += $patchedBase; continue }
        $sourceSplit = Join-Path $splitDir $split.file
        $aligned = Join-Path $clusterDir ("aligned-{0}.apk" -f $signedSplits.Count)
        $signed = Join-Path $clusterDir ("signed-{0}.apk" -f $signedSplits.Count)
        & $zipalign -f -p 4 $sourceSplit $aligned
        if ($LASTEXITCODE -ne 0) { throw "Could not align split $($split.id)." }
        & $apksigner sign --ks $keystore --ks-key-alias "crprobe-cluster" `
            --ks-pass "pass:$password" --key-pass "pass:$password" --out $signed $aligned
        if ($LASTEXITCODE -ne 0) { throw "Could not sign split $($split.id)." }
        & $apksigner verify $signed
        if ($LASTEXITCODE -ne 0) { throw "Signature verification failed for split $($split.id)." }
        $signedSplits += $signed
    }
    $packageArguments = @("package-splits", "--manifest-source", $InputApk, "--output", $OutputApk)
    foreach ($signed in $signedSplits) { $packageArguments += @("--split", $signed) }
    & $python $builder @packageArguments
    if ($LASTEXITCODE -ne 0) { throw "Could not package the signed split XAPK." }
}

Write-Host "[4/4] Verify the signed APK payload"
$verify = @($builder, "verify", "--apk", $OutputApk, "--probe", $probe)
if ($libgSha256) { $verify += @("--libg-sha256", $libgSha256) }
& $python @verify
if ($LASTEXITCODE -ne 0) { throw "Output APK verification failed." }
$settings = @"
CR_DECODED_APK=$decoded
CR_PROBE=$probe
CR_OUTPUT_APK=$OutputApk
CR_TARGET_BUILD=$TargetBuild
"@
$settingsPath = Join-Path $work "generated.env"
[IO.File]::WriteAllText($settingsPath, $settings, [Text.UTF8Encoding]::new($false))
Write-Host "Built: $OutputApk"
Write-Host "Build receipt settings: $settingsPath"
Write-Host "The probe is ready at the configured/default runtime path: $probe"
