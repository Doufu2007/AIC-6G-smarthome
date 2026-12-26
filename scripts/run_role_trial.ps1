param(
    [string]$Llama = "$env:LOCALAPPDATA\SenseHome\llama-b11010\bin\llama-server.exe",
    [string]$Model = "$env:LOCALAPPDATA\SenseHome\models\qwen2.5-1.5b-instruct-q4_k_m.gguf",
    [int]$Seed = 1226,
    [int]$Count = 24,
    [int]$Port = 18181,
    [string]$OutputPath = "role-trial.json"
)
$ErrorActionPreference = 'Stop'
if ((Test-Path -LiteralPath $OutputPath) -or !(Test-Path -LiteralPath $Model -PathType Leaf)) {
    throw 'Provide an existing GGUF and a new report path.'
}
$Process = Start-Process -FilePath $Llama -ArgumentList @('-m', ('"' + $Model + '"'), '--host', '127.0.0.1', '--port', $Port, '-ngl', '0', '-c', '2048', '-np', '2', '-t', '4', '--no-webui') -WindowStyle Hidden -PassThru
try {
    $ready = $false
    for ($i=0; $i -lt 90; $i++) {
        if ($Process.HasExited) { throw 'Server exited before benchmark.' }
        Start-Sleep -Seconds 1
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2 -MaximumRedirection 0
            if ($health.status -eq 'ok') { $ready=$true; break }
        } catch { continue }
    }
    if (!$ready -or $Process.HasExited -or !(Get-NetTCPConnection -OwningProcess $Process.Id -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)) { throw 'Local model server unavailable.' }
    python -X utf8 -B "$PSScriptRoot\paired_roles.py" --model-file $Model --port $Port --seed $Seed --count $Count --output $OutputPath
    if ($LASTEXITCODE -ne 0) { throw 'Trial failed.' }
} finally {
    if (!$Process.HasExited) { Stop-Process -InputObject $Process }
}
