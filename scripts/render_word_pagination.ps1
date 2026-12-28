param([Parameter(Mandatory=$true)][string]$InputFile,
      [Parameter(Mandatory=$true)][string]$OutputFile)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$before = @(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object Id)
$word = New-Object -ComObject Word.Application
$document = $null
$owned = $false
try {
    $new = @(Get-Process WINWORD -ErrorAction SilentlyContinue | Where-Object { $_.Id -notin $before })
    if ($new.Count -ne 1) { throw 'Could not verify an independent Word automation instance.' }
    $owned = $true
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $document = $word.Documents.Open($InputFile, $false, $true, $false)
    $document.Repaginate()
    $pages = $document.ComputeStatistics(2)
    $document.ExportAsFixedFormat($OutputFile, 17)
    @{ version = $word.Version; pages = $pages } | ConvertTo-Json -Compress
} finally {
    $noSave = 0
    try {
        if ($null -ne $document) {
            try { $document.Close([ref]$noSave) }
            finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($document) }
        }
    } finally {
        try { if ($owned) { $word.Quit([ref]$noSave) } }
        finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($word) }
    }
}
