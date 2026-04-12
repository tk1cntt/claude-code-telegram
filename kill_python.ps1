Get-Process python -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Host "Killing PID $($_.Id) started at $($_.StartTime)"
    Stop-Process -Id $_.Id -Force
}
Write-Host "Done. Remaining python processes:"
Get-Process python -ErrorAction SilentlyContinue | Select-Object Id, StartTime
