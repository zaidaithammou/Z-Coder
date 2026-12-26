$samples = (Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples
$rows = foreach ($s in $samples) {
    if ($s.CookedValue -lt 30MB) { continue }
    $procId = 0
    if ($s.InstanceName -match 'pid_(\d+)') { $procId = [int]$Matches[1] }
    $name = ''
    try { $name = (Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch {}
    [pscustomobject]@{
        Process = $name
        PID     = $procId
        MB      = [math]::Round($s.CookedValue / 1MB)
    }
}
$rows | Sort-Object MB -Descending | Select-Object -First 15 | Format-Table -AutoSize
$total = ($samples | Measure-Object CookedValue -Sum).Sum / 1MB
Write-Output ("TOTAL dedicated GPU mem: {0:N0} MB" -f $total)
