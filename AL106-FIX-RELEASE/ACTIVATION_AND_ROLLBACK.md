# AL106 — آماده‌سازی فعال‌سازی و طرح Rollback

وضعیت: **هیچ فعال‌سازی، نصب systemd، تایمر، ACL، تغییر گروه یا اتصال Paper
Runtime انجام نشده است.** فعال‌سازی Research/Shadow فقط پس از تأیید صریح مالک.

## ۱. گام A — اعتبارسنجی و ساخت بسته

با `tradercodex` و نه root:

```sh
bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

این یک فرمان جامع، فقط در workspace تازه می‌نویسد و ۲۸ آزمون، build ZIP
اصلاح‌شده، SHA-256 آن و preflight واقعی را ثبت می‌کند. نتیجهٔ مورد انتظار با
دسترسی فعلی داده: preflight exit 1، `overall_ok=false` و
`data.readable=blocked`؛ Traceback یا exit 2 ناموفق است. تا زمانی که
`data.readable`/`data.freshness` حل نشود Stage B شروع نمی‌شود.

## ۲. گام B — خواندن دادهٔ زنده (تأیید مالک)

متن تأیید مالک (یکی از روش‌ها را پر کند):

```text
APPROVE AL106 STAGE B READ-ONLY DATA ACCESS
Repository: pouryanourani1373-max/ai-trader-bridge
Workspace: AL106-FIX-RELEASE
Method: B0-Existing | B0-ACL | B0-Group | B0-Owner-Runs-Preflight-Only
Exporter unit/path or exact ACL/group change: <fill exact>
Freshness limit: 300 seconds
REAL ORDER = FALSE; AUTO APPLY = FALSE
```

- **B0-Existing (ترجیحی):** exporter محدود موجود یک snapshot کامل و اتمیک در
  مسیری خوانا برای `tradercodex` می‌نویسد؛ AL106 فقط همان snapshot را
  می‌خواند. collector تکراری ساخته نمی‌شود.
- **B0-ACL / B0-Group:** فقط اگر exporter موجود نیست و مالک دقیقاً تأیید کند؛
  حداقل خواندن/عبور، بدون نوشتن و بدون `chmod 777`. در این سند هیچ تغییری
  اعمال نشده است.
- **B0-Owner-Runs-Preflight-Only:** مالک خودش preflight را با کاربر
  `tradercodex` اجرا می‌دهد؛ هیچ تغییر مجوز لازم نیست.

پس از آماده‌شدن snapshot، همان فرمان جامع را یک بار با مسیر صریح snapshot
اجرا کنید:

```sh
AL106_SNAPSHOT=/approved/path/complete-snapshot.json \
  bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

شروع Stage B فقط وقتی مجاز است که خروجی واقعی preflight و `SUMMARY.md` در
workspace تازه وجود داشته باشد و روش B0 توسط مالک تأیید شده باشد. هیچ داده‌ای
نباید در `AL104/AL105` یا `/var/lib/nobitex-shadow-v2` نوشته شود. snapshot
باید `complete=true`، `contains_account_data=false`، timestamp تازه و
BTCUSDT/ETHUSDT/ZECUSDT را داشته باشد؛ adapter آن را fail-closed بررسی می‌کند.

## ۳. گام C — Research/Shadow (تأیید جدا)

پیش‌نیازها: Gate B واقعی، log معتبر AL105 و ۲۲۹ آزمون، رجیستری یکپارچهٔ
استراتژی‌ها، مدل هزینه و حافظهٔ پژوهش، Backup. متن تأیید جدا:

```text
APPROVE AL106 STAGE C RESEARCH SHADOW
Existing research command/unit: <exact path already on VPS>
New units if none exist: al106-research.service, al106-research-hourly.timer
Resource limits: MemoryMax=384M, CPUQuota=25%, TasksMax=32, Nice=10, TimeoutStartSec=180
REAL ORDER = FALSE; AUTO APPLY = FALSE; PAPER RUNTIME = NOT CONNECTED
```

فقط unit/timer تازهٔ AL106 در صورت نبود معادل موجود نصب می‌شود. تایمرهای
۶۰ثانیه‌ای orderbook و ۵دقیقه‌ای regime فقط در صورت نبود سرویس معادل و با
تأیید مالک؛ در غیر این صورت داخل همان چرخهٔ پژوهش با Rate Guard اجرا می‌شوند.
اولویت BTCUSDT و پوشش ETHUSDT/ZECUSDT حفظ می‌شود. هیچ سرویس تکراری ساخته
نمی‌شود. هیچ systemd/تایمری در این تحویل نصب نشده است.

## ۴. گام D/E — پایش و Paper Runtime

- D: پایش سلامت/تازگی/خطا/بازیابی/Rate Guard/منابع؛ هر خطای داده fail-closed
  و بدون معاملهٔ جبرانی.
- E: اتصال Paper Runtime فقط با تأیید جدا؛ `REAL ORDER=FALSE` و
  `EXECUTION ALLOWED=FALSE` تا تأیید جدا. هیچ Paper Runtime در این تحویل
  متصل نشده است.

## ۵. طرح Rollback

### اگر فقط اعتبارسنجی/بسته اجرا شد

- فقط پوشهٔ تازهٔ `al106-fix-validation-<UTC>` را حذف کنید؛ سرویس، داده،
  حساب‌ها و `adaptive-v8-premium.service` دست‌نخورده‌اند.
- ZIP اصلی و `al106-validation-CwsgNTI9` هرگز بازنویسی نشدند.

### اگر Stage B (ACL/گروه) تأیید و اعمال شد

- پیش از تغییر، Backup فقط‌خواندنی از ACL/گروه و وضعیت سرویس/تایمر گرفته
  شود. Rollback فقط همان ACL/گروه را به Backup برمی‌گرداند؛ داده، owner و
  سرویس اصلی تغییر نمی‌کنند؛ سپس `RUN_VPS_VALIDATION.sh` دوباره اجرا شود.

### اگر Stage C unit/timer تأیید و نصب شد

- توقف/غیرفعال‌سازی فقط unit/timer تازهٔ AL106 (پس از تأیید مالک)، حذف فایل
  unitهای تازه، `systemctl daemon-reload`، بازگرداندن ACL/گروه تأییدشده، و
  اجرای مجدد preflight.
- `adaptive-v8-premium.service`، تایمرها، حساب‌ها، F30، تاریخچه، دادهٔ
  AL104/AL105 و Paper Runtime هرگز stop/restart/remove نمی‌شوند.

### توقف اضطراری

فقط توقف/غیرفعال‌کردن unit/timer تازهٔ AL106 پس از تأیید مالک؛ بدون تغییر
سرویس اصلی، Paper Runtime یا حساب‌ها.

## ۶. پرچم‌های ثابت و بدون تغییر

```text
REAL TRADING = OFF
REAL ORDER = FALSE
EXECUTION ALLOWED = FALSE
RESEARCH ONLY = TRUE
PAID API = FALSE
AUTO APPLY = FALSE
PRODUCTION MODIFIED = FALSE
```

هیچ نسخهٔ پژوهشی تکراری، collector تکراری، تغییر `main`/PR/queue/allowlist،
تغییر حساب/F30/ریسک یا لینک عمومی Google Drive در این تحویل ایجاد نشد.
