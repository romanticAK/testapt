# Memory

## 踩坑记录

- 本机 PowerShell 的 Out-File -Encoding utf8 会写 BOM，导致 Python json.load 报 Unexpected UTF-8 BOM；读入用户给的 JSON 一律用 encoding="utf-8-sig"
