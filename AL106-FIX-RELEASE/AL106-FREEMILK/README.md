# AL106 FreeMilk handover — پیش‌پرواز فعال‌سازی پژوهشگر مستقل

این پوشه نسخهٔ اصلاح‌شدهٔ سازگاری VPS در workspace جداگانه است؛ ZIP و پوشهٔ
اصلی دست‌نخورده مانده‌اند. خطای واقعی VPS این بود:

`TypeError: Path.is_dir() got an unexpected keyword argument 'follow_symlinks'`

خطا از دو موجودی `strategy_bank_inventory` و `rate_guard_inventory` بود که روی
`Path`های حاصل از `Path.iterdir()` متد `is_dir(follow_symlinks=False)` را صدا
می‌زدند؛ این keyword روی `Path` تا Python 3.12 پشتیبانی نمی‌شود. اصلاح با
`lstat` انجام شد و برای خواندن‌های حساس `O_NOFOLLOW`/`fstat` به کار رفت.

این نسخه فقط ابزار فقط‌خواندنی و fail-closed برای اجرای مالک/OpenCode روی VPS
است. **آزمون‌ها و preflight واقعی VPS باید با `RUN_VPS_VALIDATION.sh` اجرا
شوند؛ در این workspace نتیجهٔ VPS ادعا نمی‌شود. جزئیات اجرای واقعی در
`../REPORT_FA.md` و `../HANDOFF.md` است. پرچم‌ها و مرزهای دسترسی تغییر نکرده‌اند.

## فایل‌ها

- `al106_preflight.py` — ابزار اصلی پیش‌پرواز؛ فقط کتابخانهٔ استاندارد پایتون.
- `test_al106_preflight.py` — ۱۲ آزمون قبلی + آزمون‌های سازگاری Path، symlink،
  مجوز محدود، build_report و CLI؛ فقط پوشه/ZIP موقت.
- `al106_live_snapshot_adapter.py` — adapter فقط‌خواندنی برای snapshot اتمیک
  exporter موجود؛ collector/شبکه/دسترسی مستقیم به دادهٔ خصوصی ندارد.
- `test_al106_live_adapter.py` — آزمون‌های adapter با snapshot موقت.
- `make_manifest.py` — ساخت/بررسی `SHA256SUMS` بسته؛ بدون نوشتن مگر با `--write`.
- `REPORT_FA.md` — گزارش پایه با تفکیک شاهد و ادعا؛ گزارش نهایی اصلاح در
  `../REPORT_FA.md` است.
- `ACCESS_REQUEST.md` — درخواست حداقلی و فقط‌خواندنی دسترسی.
- `ACTIVATION_PLAN.md` — مراحل A تا E و دروازه‌های تأیید مالک.
- `HANDOFF.md` — مرزهای بسته؛ handoff اصلاح در `../HANDOFF.md` است.
- `CHECKPOINT.json` — وضعیت ماشین‌خوان تحویل پایه.
- `SAFETY.txt` — پرچم‌های ثابت ایمنی.

## اجرای امن روی VPS

پیش‌نیاز: بسته در workspace خوانا برای `tradercodex` باشد. فرمان جامع و
آماده در `../RUN_VPS_VALIDATION.sh` است؛ آن را با `tradercodex` (نه root)
اجرا کنید. این کار هیچ systemd، ACL، سرویس، حساب یا Paper Runtime را تغییر
نمی‌دهد.

```sh
set -eu
[ "$(id -un)" = tradercodex ] || { echo 'Run as tradercodex, not root' >&2; exit 2; }
cd /home/tradercodex/AL106-FIX-RELEASE
bash RUN_VPS_VALIDATION.sh
```

`--out` فقط پوشهٔ تازهٔ خصوصی می‌سازد. اگر ابزار به داده، ZIP یا سرویس دسترسی
نداشته باشد، `overall_ok=false` و کد خروجی ۱ می‌دهد؛ گزارش همچنان نوشته
می‌شود. ابزار هیچ‌گاه `systemctl start/stop/enable`، `chmod`، `sudo`، `pip`،
`curl` یا سفارش صرافی اجرا نمی‌کند.

## چه چیزهایی بررسی می‌شود

- کاربر اجرا (`tradercodex`، نه root)، گروه‌ها، نسخهٔ سیستم‌عامل و پایتون.
- وجود `AL104-research` و `AL105-research` و خوانایی گزارش فارسی.
- SHA-256 دقیق ZIP و در صورت وجود sidecar، تطبیق آن.
- سلامت ZIP (`testzip`)، مسیرهای ناامن، نام‌های تکراری، symlink و رمزنگاری.
- یافتن هش مانیفست تحویل‌شده و بررسی مدخل‌های مانیفست در حد بودجهٔ هش.
- شاهد log برای ۲۲۹ آزمون موفق؛ ادعای گزارش/چک‌پوینت به‌تنهایی «اجرا» حساب نمی‌شود.
- `adaptive-v8-premium.service`، تایمرها، فرایندها، قفل‌ها، صف bridge، بانک
  استراتژی، Rate Guard، Backup و منابع.
- خوانایی و تازگی داده `/var/lib/nobitex-shadow-v2` فقط با `stat`/فهرست‌کردن
  محدود؛ محتوای فایل‌های داده خوانده نمی‌شود.
- آمادگی پژوهشگر (یادگیری از نتایج، dedup، سه زیان متوالی، رژیم، هزینه،
  BTC/ETH/ZEC، بازیابی و Research/Shadow) فقط به‌صورت bounded keyword
  inventory؛ «ذکر در متن» شاهد رفتار یا سودآوری نیست. هیچ ادعای سودآوری
  نمی‌شود و native-paper جای AL105 را نمی‌گیرد.

## مرز دسترسی

پوشه و ZIP اصلی و `/home/tradercodex/al106-validation-CwsgNTI9` دست‌نخورده
باقی می‌مانند. هیچ ACL، `chmod`، `chown`، عضویت گروه، systemd، تایمر، حساب،
F30، ریسک یا Paper Runtime بدون تأیید مالک تغییر نمی‌کند. دادهٔ زنده فقط پس از
Stage B و با روش تأییدشده خوانده می‌شود؛ snapshot adapter جای collector
تکراری را نمی‌گیرد.
