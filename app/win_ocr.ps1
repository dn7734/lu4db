param(
    [Parameter(Mandatory = $false)]
    [string]$ImagePath = "",
    [switch]$Server,
    [switch]$Boxes
)

$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
$getBitmapMethod = [Windows.Graphics.Imaging.BitmapDecoder].GetMethod('GetSoftwareBitmapAsync', [Type[]]@())

function Await-WinRtTask {
    param($WinRtTask, [Type]$ResultType, [int]$TimeoutMs = 8000)
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    if (-not $netTask.Wait($TimeoutMs)) {
        throw "WinRT task timed out after ${TimeoutMs}ms"
    }
    return $netTask.Result
}

function New-OcrEngine {
    $enLang = [Windows.Globalization.Language]::new('en-US')
    $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($enLang)
    if (-not $eng) {
        $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    return $eng
}

function Invoke-OcrOnFile {
    param($Engine, [string]$Path, [bool]$WithBoxes = $false)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Image file not found: $Path"
    }
    # Read BMP into MemoryStream immediately with ReadWrite|Delete sharing so the disk file is NEVER locked during WinRT OCR!
    $shareMode = [System.IO.FileShare]([int][System.IO.FileShare]::ReadWrite -bor [int][System.IO.FileShare]::Delete)
    $fs = [System.IO.FileStream]::new($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $shareMode)
    $ms = New-Object System.IO.MemoryStream
    try {
        $fs.CopyTo($ms)
    }
    finally {
        $fs.Dispose()
    }
    $ms.Position = 0
    $stream = $null
    $bitmap = $null
    try {
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
        $decoder = Await-WinRtTask ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRtTask ($getBitmapMethod.Invoke($decoder, @())) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $ocrResult = Await-WinRtTask ($Engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $out = New-Object System.Collections.Generic.List[string]
        if ($WithBoxes) {
            foreach ($line in $ocrResult.Lines) {
                foreach ($w in $line.Words) {
                    if ($w.Text) {
                        $r = $w.BoundingRect
                        $x = [int][math]::Round($r.X)
                        $y = [int][math]::Round($r.Y)
                        $bw = [int][math]::Round($r.Width)
                        $bh = [int][math]::Round($r.Height)
                        $out.Add("<<<BOX>>> $x|$y|$bw|$bh|$($w.Text)")
                    }
                }
            }
        }
        foreach ($line in $ocrResult.Lines) {
            if ($line.Text) {
                $out.Add($line.Text)
            }
        }
        return $out
    }
    finally {
        if ($bitmap) { $bitmap.Dispose() }
        if ($stream) { $stream.Dispose() }
        if ($ms) { $ms.Dispose() }
        $ocrResult = $null
        $decoder = $null
    }
}

$engine = New-OcrEngine
if (-not $engine) {
    Write-Error "No Windows OCR recognizer language available."
    exit 2
}

if ($Server) {
    $frameCount = 0
    while (($line = [Console]::In.ReadLine()) -ne $null) {
        $path = $line.Trim()
        if (-not $path) {
            continue
        }
        if ($path -eq 'EXIT') {
            break
        }
        try {
            $withBoxes = $false
            $realPath = $path
            if ($path.StartsWith('BOXES|')) {
                $withBoxes = $true
                $realPath = $path.Substring(6).Trim()
            }
            $recognized = Invoke-OcrOnFile -Engine $engine -Path $realPath -WithBoxes:$withBoxes
            foreach ($txt in $recognized) {
                [Console]::Out.WriteLine($txt)
            }
        }
        catch {
            [Console]::Out.WriteLine("<<<OCR_ERR>>> $($_.Exception.Message)")
        }
        [Console]::Out.WriteLine('<<<OCR_END>>>')
        [Console]::Out.Flush()
        $recognized = $null
        $frameCount++
        if (($frameCount % 30) -eq 0) {
            [GC]::Collect(2, [GCCollectionMode]::Optimized)
        }
        elseif (($frameCount % 10) -eq 0) {
            [GC]::Collect(1, [GCCollectionMode]::Optimized)
        }
    }
    exit 0
}

if (-not $ImagePath) {
    Write-Error "Specify -ImagePath or -Server."
    exit 1
}

try {
    $recognized = Invoke-OcrOnFile -Engine $engine -Path $ImagePath -WithBoxes:$Boxes
    foreach ($txt in $recognized) {
        Write-Output $txt
    }
}
catch {
    Write-Error $_.Exception.Message
    exit 1
}
