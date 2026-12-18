> این سند پایهٔ تحویل اولیه است. برای اصلاح سازگاری VPS، ۲۸ آزمون،
> workspace جداگانه و فرمان اجرای واقعی، `../HANDOFF.md` و `../REPORT_FA.md`
> را بخوانید. ZIP و پوشهٔ اعتبارسنجی اولیه دست‌نخورده‌اند.

# AL106 handover — ادامهٔ کار برای OpenCode / عامل بعدی

تاریخ گزارش: ۲۰۲۶-۱۲-۱۸ (UTC، بر پایهٔ شواهد bridge)
وضعیت: **Stage A code/package prepared; 12/12 offline tests passed in Pyodide/WASM; VPS preflight NOT executed.**
شاخه: `research/al106-freemilk-handoff` در `ai-trader-bridge` (جدید؛ `main` و PRهای موجود دست‌نخورده).

## ۱. وضعیت واقعی محیط در این تحویل

- این چت در FreeMilk روی دستگاه بود؛ نه shell داخلی داشت، نه دسترسی مستقیم
  به VPS و نه `/home/tradercodex/AL105-research`.
- با ابزار فایل و Git، پروژهٔ محلی «AI TRADER V8.9» باز شد. محتویات آن فقط
  شامل `AL103/`، `AL103-harness/`، `ai-trader-bridge/`،
  `ai-trader-reporting/` و `okx-multi-agent-trader/` بود.
- `AL104-research` و `AL105-research` در این پوشه نبودند؛ پس هر ادعای مربوط
  به آن‌ها در `REPORT_FA.md` به‌عنوان «تحویل‌شده/تأییدنشده در این چت» علامت
  خورده است، نه نتیجهٔ بازبینی مستقل.
- در `ai-trader-bridge` شاخهٔ محلی `research/fm-research-20261217-11` تمیز و
  هم‌گام با `origin/research/fm-research-20261217-11` بود؛ PR #3 در GitHub
  به‌صورت **draft** وجود دارد. این با سند قدیمی `TRANSFER_TO_CODEX.md` که
  «هنوز push/PR نشده» می‌گوید ناسازگار است؛ سند قدیمی را بازنویسی نکردیم.
  `origin/main` تا `775dd78` جلو رفته است.
- در `okx-multi-agent-trader` تغییرات commit‌نشدهٔ قبلی وجود دارد
  (`README.md`، `src/main.py`، `tests/unit/test_main_api.py` و پوشهٔ untracked
  `src/research_memory/`). این‌ها دست‌نخورده باقی ماندند؛ آن‌ها را commit،
  discard یا بازنویسی نکنید.
- آخرین شاهد واقعی bridge که در این چت خوانده شد:
  `OC-NOB-NATIVE-20261218-02.json` با زمان `2026-12-18T02:22:34Z`:
  paper closed=335، wins=30، losses=305، open=0، net_usdt≈-12.4165،
  fees_usdt≈8.1902، entries_enabled=true، state=verified؛ researcher
  eligible=318، matched=307، fresh=true، report_status=insufficient_evidence.
  این شاهد **native paper نوبیتکس** و از `root_exporter_summary` است؛ نه شاهد
  AL105 autonomous research و نه جایگاه Paper Runtime.
- هیچ سرویس، تایمر، مجوز، حساب، داده، F30، ریسک یا Paper Runtime تغییر نکرد.

## ۲. خروجی این تحویل

پوشهٔ تازهٔ `AL106-FREEMILK/` در شاخهٔ `research/al106-freemilk-handoff` در
`ai-trader-bridge` قرار گرفت. `main`، PRهای موجود، `okx-multi-agent-trader` و
repoهای دیگر تغییر نکردند.

- `al106_preflight.py` — ابزار واقعی، فقط‌خواندنی، stdlib-only، fail-closed.
- `test_al106_preflight.py` — آزمون‌های آفلاین helperها با پوشه/ZIP موقت.
- `make_manifest.py` — ساخت/بررسی `SHA256SUMS`؛ بدون نوشتن مگر با `--write`.
- `README.md`، `REPORT_FA.md`، `ACCESS_REQUEST.md`، `ACTIVATION_PLAN.md`،
  `CHECKPOINT.json`، `SAFETY.txt`.
- `ACTIVATION_PLAN.md` شامل برنامهٔ اجرایی مراحل B/C و متن تأیید مالک است؛
  هیچ unitی نصب/فعال نشد.

آزمون‌های این بسته در Pyodide 314.0.8 / Python 3.14.2 WebAssembly (با stubهای
`grp`/`pwd`) اجرا شدند: **۱۲/۱۲ موفق، صفر failure/error/skip**. `py_compile`
سه فایل `ok` بود؛ `SHA256SUMS` ساخته و `make_manifest.py --check` موفق شد؛ ZIP
ساخته شد و `zipfile.testzip()` خطا نداد؛ همان ۱۲ آزمون از ZIP استخراج‌شده هم
موفق شدند. این‌ها آزمون‌های آفلاین‌اند و جای preflight واقعی VPS یا ۲۲۹ آزمون
تحویل‌شدهٔ AL105 را نمی‌گیرند؛ `al106_preflight.py` هنوز روی VPS اجرا نشده.

## ۳. کار بعدی OpenCode / مالک روی VPS

0. بسته از شاخهٔ `research/al106-freemilk-handoff` در
   `ai-trader-bridge` قابل دریافت است؛ `AL106-FREEMILK.zip` و
   `AL106-FREEMILK.MANIFEST.json` کنار هم در ریشهٔ همان شاخه هستند.
1. پوشهٔ `AL106-FREEMILK` را به VPS منتقل کنید؛ پیشنهاد:
   `/home/tradercodex/AL106-FREEMILK`.
2. ابتدا آزمون خود ابزار را با کاربر `tradercodex` اجرا کنید (فقط temp)، سپس
   در صورت نیاز manifest بستهٔ AL106 را بسازید:

   ```sh
   set -eu
   [ "$(id -un)" = tradercodex ] || { echo 'Run as tradercodex, not root' >&2; exit 2; }
   cd /home/tradercodex/AL106-FREEMILK
   python3 -B -m unittest -v test_al106_preflight.py
   python3 -B make_manifest.py --write
   python3 -B make_manifest.py --check
   sha256sum SHA256SUMS > SHA256SUMS.sha256
   ```

   `make_manifest.py --write` فقط `SHA256SUMS` را می‌نویسد و اگر از قبل موجود
   باشد بدون `--overwrite` رد می‌کند. این manifest مخصوص بستهٔ AL106 است، نه
   manifest تحویل‌شدهٔ AL105.

3. سپس preflight فقط‌خواندنی Stage A را اجرا کنید:

   ```sh
   set -eu
   [ "$(id -un)" = tradercodex ] || { echo 'Run as tradercodex, not root' >&2; exit 2; }
   cd /home/tradercodex
   python3 -B /home/tradercodex/AL106-FREEMILK/al106_preflight.py \
     --out "/home/tradercodex/al106-preflight-$(date -u +%Y%m%dT%H%M%SZ)"
   echo "exit=$?"
   ```

4. خروجی `preflight.json` و `preflight.md` را در چت برگردانید. هیچ number
   تحویل‌شده (۲۲۹ آزمون، ۲۱۶۷ معامله، ۶۲۸ سودده، ۱۵۳۹ زیان‌ده، ۱۴۵۳ منفی،
   ZIP و هش‌ها) را بدون تطبیق با خروجی واقعی تأییدشده اعلام نکنید.
5. اگر `data.readable`/`data.freshness` یا `al105.tests.229` block است:
   `ACCESS_REQUEST.md` را ببینید. تا تأیید مالک، مجوز/systemd/data را تغییر
   ندهید و collector تکراری نسازید.
6. فقط پس از `overall_ok=true` (یا پس از تأیید صریح مالک برای استثنا) Stage B
   را طبق `ACTIVATION_PLAN.md` شروع کنید. B فقط خواندن داده و adapter
   فقط‌خواندنی است؛ `REAL ORDER=false`.
7. Stage C پس از تأیید جداگانهٔ مالک و فقط با preflight واقعی B. هیچ
   `systemctl enable/start`، تایمر یا تغییر محیط بدون تأیید اجرا نشود.
8. Stage E (Paper Runtime) تأیید جداگانه دارد؛ در AL106 `EXECUTION ALLOWED=false`
   و `REAL ORDER=false` باقی می‌ماند.

## ۴. نکته‌های ایمنی برای ادامه‌دهنده

- `al106_preflight.py` را با root اجرا نکنید؛ خودش fail-closed است.
- از `chmod 777`، نوشتن در `/var/lib/nobitex-shadow-v2`، ساخت collector
  تکراری، `systemctl stop/restart` سرویس اصلی و خواندن `.env`/کلید API پرهیز
  کنید.
- برای AL105، ZIP و مانیفست را با hashهای تحویل‌شده بررسی کنید؛ hashها را از
  گزارش‌ها کپی نکنید، از خود فایل‌ها محاسبه کنید.
- اگر دسترسی VPS ندارید، صادقانه همین را ثبت کنید و درخواست دسترسی
  `ACCESS_REQUEST.md` را به مالک بدهید؛ دسترسی را جعل نکنید.
- قبل از هر تغییر operational، Backup/Checkpoint و تأیید صریح مالک بگیرید.
- پرچم‌های ثابت: `REAL TRADING = OFF`، `REAL ORDER = FALSE`،
  `EXECUTION ALLOWED = FALSE`، `RESEARCH ONLY = TRUE`، `PAID API = FALSE`،
  `AUTO APPLY = FALSE`، `PRODUCTION MODIFIED = FALSE`.
