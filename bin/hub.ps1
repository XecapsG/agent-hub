# For the AIs in PowerShell, as bin/hub in Git Bash. A person types bin\hub.cmd, because Windows does not let everybody start a script. The words travel in a variable: cmd.exe reads some signs in them as its own, and Windows PowerShell
# loses quotation marks and empty words.
if ($args.Count -and $args[0] -eq 'demo') {
  & "$PSScriptRoot\hub.cmd" @args
  exit $LASTEXITCODE
}
$words = ''
foreach ($one in $args) { foreach ($word in @($one)) { $words += "$word" + [char]0 } }
$OutputEncoding = New-Object Text.UTF8Encoding $false
$before = [Console]::OutputEncoding
try {
  $env:HUB_FROM = (Get-Location).ProviderPath
  $env:HUB_WORDS = [Convert]::ToBase64String($OutputEncoding.GetBytes($words))
  try { [Console]::OutputEncoding = $OutputEncoding } catch { }
  if ($MyInvocation.ExpectingInput) { $input | & "$PSScriptRoot\hub.cmd" --words } else { & "$PSScriptRoot\hub.cmd" --words }
} finally {
  Remove-Item Env:HUB_WORDS, Env:HUB_FROM -ErrorAction SilentlyContinue
  try { [Console]::OutputEncoding = $before } catch { }
}
exit $LASTEXITCODE
