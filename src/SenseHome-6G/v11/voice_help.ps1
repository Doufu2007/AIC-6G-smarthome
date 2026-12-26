# Windows desktop recognizer. A microphone is used only with explicit -Microphone.
[CmdletBinding(DefaultParameterSetName='file')]
param(
    [Parameter(Mandatory,ParameterSetName='file')][string[]]$Wave,
    [Parameter(ParameterSetName='file')][switch]$Denoise,
    [Parameter(Mandatory,ParameterSetName='mic')][switch]$Microphone,
    [ValidateRange(1,300)][int]$Seconds=15,
    [switch]$Replay
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new([cultureinfo]::GetCultureInfo('zh-CN'))
try {
    $grammar = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'voice_grammar.json') -Encoding utf8 -Raw | ConvertFrom-Json
    $phrases = [System.Speech.Recognition.Choices]::new([string[]]($grammar.help + $grammar.ignore))
    $builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture=$recognizer.RecognizerInfo.Culture
    $builder.Append($phrases)
    $recognizer.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
    if ($Microphone) { $Wave=@('device') }
    if ($Replay -and $Wave.Count -ne 1) { throw 'Choose a single file for replay' }
    foreach ($source in $Wave) {
        $filtered=$null
        try {
            if ($Microphone) { $recognizer.SetInputToDefaultAudioDevice() }
            else {
                $path=(Resolve-Path -LiteralPath $source).Path
                if ($Denoise) {
                    $filtered=Join-Path ([IO.Path]::GetTempPath()) ("sensehome-"+[guid]::NewGuid().ToString('N')+".wav")
                    python -B (Join-Path $PSScriptRoot 'voice_filter.py') $path $filtered
                    if ($LASTEXITCODE -ne 0) { throw 'Voice filtering failed' }
                    $path=$filtered
                }
                $recognizer.SetInputToWaveFile($path)
            }
            $result=$recognizer.Recognize([TimeSpan]::FromSeconds($Seconds))
        } finally {
            $recognizer.SetInputToNull()
            if ($filtered -and (Test-Path -LiteralPath $filtered -PathType Leaf)) {
                Remove-Item -LiteralPath $filtered
            }
        }
        $matched=$null -ne $result -and $result.Confidence -ge 0.65 -and $result.Text -in $grammar.help
        [pscustomobject]@{help=$matched;confidence=$result.Confidence;source=$PSCmdlet.ParameterSetName} | ConvertTo-Json -Compress
        if (-not ($matched -and $Replay)) { continue }
        if (-not $env:SENSEHOME_OPERATOR_KEY) { throw 'Set SENSEHOME_OPERATOR_KEY for local replay' }
        $headers=@{Authorization="Bearer $env:SENSEHOME_OPERATOR_KEY"; 'X-SenseHome-Session'=[guid]::NewGuid().ToString('N')}
        $body=@{event_id=[guid]::NewGuid().ToString('N');area_id='模拟家庭';report=@{serviceId='transcript';text=$result.Text}}|ConvertTo-Json
        Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/v1/care/replay' -Method Post -Headers $headers -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json' -MaximumRedirection 0
        [System.Media.SystemSounds]::Exclamation.Play()
    }
} finally { $recognizer.Dispose() }
