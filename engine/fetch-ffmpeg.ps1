# Descarga FFmpeg 9.1 shared LGPL v3 (BtbN) fuera del repositorio.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$asset = 'ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip'
$url   = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip'
$sha   = '6a8af335105d39a89a4314b03d913e5e2d37a54301ba3c88e9d4a02b04fdced7'
$deps  = Join-Path $env:LOCALAPPDATA 'NakoEditor\deps'
$zip   = Join-Path $deps $asset
$root  = Join-Path $deps ([IO.Path]::GetFileNameWithoutExtension($asset))

New-Item -ItemType Directory -Force $deps | Out-Null
if (-not (Test-Path $zip)) { Invoke-WebRequest $url -OutFile $zip -UseBasicParsing }
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) { throw "SHA256 no coincide: $zip" }
if (-not (Test-Path $root)) { Expand-Archive $zip -DestinationPath $deps }

foreach ($lib in 'avformat','avcodec','avutil','swresample','swscale') {
    foreach ($p in "include\lib$lib\$lib.h", "lib\lib$lib.dll.a", "bin\$lib-*.dll") {
        if (-not (Test-Path (Join-Path $root $p))) { throw "Falta $p" }
    }
}
if (-not (Test-Path (Join-Path $root 'LICENSE.txt'))) { throw 'Falta LICENSE.txt' }

$conf = (& (Join-Path $root 'bin\ffmpeg.exe') -hide_banner -version) -match '^configuration:'
if (-not $conf) { throw 'No se pudo leer la configuracion de FFmpeg' }
if ("$conf" -match '--enable-(gpl|nonfree)') { throw 'Licencia no permitida: GPL o nonfree' }
if ("$conf" -notmatch '--enable-version3') { throw 'Se esperaba LGPL v3' }

"SHA256 OK: $sha"
"LICENCIA: $((Get-Content (Join-Path $root 'LICENSE.txt') | Where-Object { $_.Trim() } | Select-Object -First 2 | ForEach-Object { $_.Trim() }) -join ' | ')"
'CONFIG: sin gpl/nonfree, con version3'
Get-ChildItem (Join-Path $root 'bin\*.dll') | ForEach-Object Name
"FFMPEG_ROOT=$root"
