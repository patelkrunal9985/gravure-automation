# Test: does the custom-URI -> UNC transform survive real folder names?
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_uri_transform.ps1
$uris = @(
  "gravure:2627/July/YASHRAJ%20GRAPHICS/KG2627070268/Customer%20Files",
  "gravure:2627/July/LAKSHMI%20PHOTO%20GRAVERS/KG2627070047/Customer%20Files",
  "gravure:2526/August/JPINX/KG2526080117/Artpro%20Approved",
  "gravure:2627/July/YASHRAJ%20GRAPHICS/KG2627070268"
)
foreach ($u in $uris) {
  $rel = $u -replace '^gravure:/*', ''
  $rel = [Uri]::UnescapeDataString($rel) -replace '/', '\'
  $unc = '\\KREATIV\KGAUTOMATION\' + $rel
  Write-Output $u
  Write-Output ("   -> " + $unc)
}

# Negative check: a path traversal attempt must not escape the share.
$evil = "gravure:2627/../../Windows/System32"
$rel = $evil -replace '^gravure:/*', ''
$rel = [Uri]::UnescapeDataString($rel) -replace '/', '\'
$unc = [System.IO.Path]::GetFullPath('\\KREATIV\KGAUTOMATION\' + $rel)
Write-Output ""
Write-Output ("traversal input : " + $evil)
Write-Output ("naive result    : \\KREATIV\KGAUTOMATION\2627\..\..\Windows\System32")
Write-Output ("normalised      : " + $unc)
