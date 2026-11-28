# Zero Pocket LMI Internet Collector

Free, AI-free Windows desktop app that searches the public internet for Bangladesh company and job-market data.

* **Company Search** - enter a company (and optionally its website): official site, contacts, socials, careers page, vacancies.
* **Industry Search** - pick an industry + location: discovers companies (Wikipedia/Wikidata + Bing/DuckDuckGo/Mojeek), then collects their vacancies.
* Every record keeps its source URL, an evidence snippet, a collection date and a status: **Verified / Needs Review / Failed-Rejected**.
* CSV export (Excel / Google Sheets), local history, resume, analytics. No API keys, no paid services, no AI.

## Get the installer
1. Upload these files to your GitHub repository (Add file > Upload files), commit to `main`.
2. Open the **Actions** tab; wait for **Build Windows Installer** to turn green (about 6-10 minutes).
3. Open **Releases** (right side of the repo page) and download `ZeroPocket_LMI_Collector_Installer.exe`. Double-click it.

Your data lives in `%LOCALAPPDATA%\ZeroPocketLMI` (database, crash log).

## Limits (honest)
* Free search engines may block automated requests; the app then tries the next source and reports failures - it never hides them.
* Pages that only show jobs after JavaScript runs, or sites forbidding bots in robots.txt, cannot be read. Those are logged.
* "Verified" needs an official-domain source with structured data; text-rule extractions are always "Needs Review".
