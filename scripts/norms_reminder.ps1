# Monthly reminder: check RF electrical norms relevance.
$project = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
$watch = Join-Path $project "docs\norms-watch.md"
$msg = "Пора проверить актуальность норм РФ для проекта electrician-kit-ru.`n`nОткройте файл:`n$watch`n`nПроверьте ПУЭ, СП 256, ГОСТ Р 50571, ГОСТ 31996, ППР РФ и ТУ."
try {
  Add-Type -AssemblyName PresentationFramework | Out-Null
  [System.Windows.MessageBox]::Show($msg, "Мониторинг норм (раз в месяц)", "OK", "Information") | Out-Null
} catch {
  # fallback
  Write-Host $msg
}
