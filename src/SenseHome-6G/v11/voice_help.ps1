# Windows desktop recognizer. A microphone is used only with explicit -Microphone.
[CmdletBinding(DefaultParameterSetName='file')]
param(
    [Parameter(Mandatory,ParameterSetName='file')][string]$Wave,
    [Parameter(Mandatory,ParameterSetName='mic')][switch]$Microphone,
    [ValidateRange(1,300)][int]$Seconds=15,
    [switch]$Replay
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new([cultureinfo]::GetCultureInfo('zh-CN'))
try {
    $phrases = [System.Speech.Recognition.Choices]::new([string[]]@('救命','救命啊','快来人救命啊','救救我','帮帮我','我需要帮助','打开客厅灯','没有人喊救命'))
    $builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture=$recognizer.RecognizerInfo.Culture
    $builder.Append($phrases)
    $recognizer.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
    if ($Microphone) { $recognizer.SetInputToDefaultAudioDevice() }
    else { $recognizer.SetInputToWaveFile((Resolve-Path -LiteralPath $Wave).Path) }
    $result=$recognizer.Recognize([TimeSpan]::FromSeconds($Seconds))
    $matched=$null -ne $result -and $result.Confidence -ge 0.65 -and $result.Text -in @('救命','救命啊','快来人救命啊','救救我','帮帮我','我需要帮助')
    [pscustomobject]@{help=$matched;confidence=$result.Confidence;source=$PSCmdlet.ParameterSetName} | ConvertTo-Json -Compress
    if ($matched -and $Replay) {
        if (-not $env:SENSEHOME_OPERATOR_KEY) { throw 'Set SENSEHOME_OPERATOR_KEY for local replay' }
        $headers=@{Authorization="Bearer $env:SENSEHOME_OPERATOR_KEY"; 'X-SenseHome-Session'=[guid]::NewGuid().ToString('N')}
        $body=@{event_id=[guid]::NewGuid().ToString('N');area_id='模拟家庭';report=@{serviceId='transcript';text=$result.Text}}|ConvertTo-Json
        Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/v1/care/replay' -Method Post -Headers $headers -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json' -MaximumRedirection 0
        [System.Media.SystemSounds]::Exclamation.Play()
    }
} finally { $recognizer.Dispose() }
