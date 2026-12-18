# AL106 — گزارش نهایی رفع سازگاری VPS و آماده‌سازی پژوهشگر

تاریخ UTC: ۲۰۲۶-۱۲-۱۸
Workspace اصلاح: `AL106-FIX-RELEASE/` (جدا از ZIP و پوشهٔ اعتبارسنجی قبلی)
مخزن: `pouryanourani1373-max/ai-trader-bridge`

> وضعیت صادقانه: **کد در workspace جداگانه اصلاح و آزمون‌ها و اسکریپت جامع VPS
> آماده شد؛ آزمون کامل روی VPS و ساخت ZIP اصلاح‌شده در این چت اجرا نشد، چون این
> چت shell/VPS ندارد.** یک micro-test دقیق خطای Path در Pyodide/Python 3.11.3
> در همین چت اجرا شد. برای اجرای واقعی، فقط `RUN_VPS_VALIDATION.sh` را با
> `tradercodex` اجرا کنید؛ نتیجهٔ واقعی، SHA بسته و موانع را در `SUMMARY.md`
> و `AL106-FIXED-PACKAGE.MANIFEST.json` می‌نویسد. هیچ نتیجهٔ VPS جعل نشده است.

## ۱. شواهد قطعی تحویل‌شده روی VPS

این مقادیر شواهد تحویل‌شدهٔ VPS هستند و در این workspace دوباره روی VPS خوانده
نشدند:

- Original ZIP: `/root/AL106-FREEMILK-VERIFIED.zip`
- اندازه: `51604 bytes`
- SHA-256:
  `b24c73d9efed13c04b26a2f260c32272c08245ccedaf549bc544cbdd39bad297`
- Validation workspace: `/home/tradercodex/al106-validation-CwsgNTI9`
- Extracted source:
  `/home/tradercodex/al106-validation-CwsgNTI9/extracted/AL106-FREEMILK/`
- تمام hashها و ۱۲ آزمون قبلی روی VPS واقعی تأیید شده‌اند.
- `adaptive-v8-premium.service` فعال است.
- خطای واقعی: `al106_preflight.py` خط ۱۵۱۹ در `strategy_bank_inventory()`:
  `Path.is_dir() got an unexpected keyword argument 'follow_symlinks'`.

## ۲. علت و اصلاح جامع Python / pathlib

`home.iterdir()` اشیای `Path` برمی‌گرداند، نه `DirEntry`. پارامتر
`Path.is_dir(follow_symlinks=...)` و `Path.is_file(follow_symlinks=...)` در
Python 3.13 اضافه شده است. خطای VPS ثابت می‌کند Python سرور کمتر از 3.13 است.
در micro-test همین چت با Pyodide 0.25.1 / Python 3.11.3 همان TypeError بازتولید
شد:

```text
python 3.11.3
legacy_path_kw: TypeError: Path.is_dir() got an unexpected keyword argument 'follow_symlinks'
lstat_is_dir: True
lstat_is_file: True
o_nofollow_regular: True
o_nofollow_symlink: OSError errno=32
```

تغییرات `AL106-FREEMILK/al106_preflight.py` (نسخهٔ ابزار `1.1.0`):

1. افزودن `lstat_is_directory(path)` و `lstat_is_regular_file(path)` با
   `os.lstat`/`stat.S_ISDIR`/`stat.S_ISREG`؛ هرگز symlink پایانی دنبال نمی‌شود.
2. رفع `strategy_bank_inventory()` و `rate_guard_inventory()` که عامل خطا بودند.
3. بررسی همهٔ کاربردهای `Path.is_dir()`/`Path.is_file()`/`Path.iterdir()` و
   `DirEntry`:
   - `Path.is_dir/is_file` در inventoryها و جست‌وجوهای امنیتی با helper
     `lstat` جایگزین شد؛
   - `entry.is_dir/is_file(follow_symlinks=False)` فقط روی `DirEntry`های
     `os.scandir` استفاده می‌شود؛ API آن از Python 3.5 پشتیبانی شده است؛
   - `Path.iterdir()` فقط با sort و سپس کنترل symlink/no-follow روی هر entry
     می‌ماند؛ هیچ keyword ناسازگاری به `Path` داده نمی‌شود.
4. کنترل symlink و fail-closed:
   - `read_text_bounded()` و `read_tail_text()` با `os.open`، `O_NOFOLLOW`،
     `O_CLOEXEC`، `fstat` و بررسی regular file انجام می‌شوند؛
   - `sha256_file()` برای فایل غیر-symlink هم با `O_NOFOLLOW` باز می‌کند و اگر
     در میانهٔ کار symlink شود، fail-closed برمی‌گردد؛ symlink صریح همچنان
     علامت‌گذاری و رفتار قبلی‌اش حفظ شده است؛
   - FDها با `os.fdopen`/`close` بسته می‌شوند و read دارای سقف بایت است.
5. `main()` یک `fatal_report()` fail-closed دارد: هر خطای پیش‌بینی‌نشده به جای
   traceback، گزارش JSON/MD با `overall_ok=false` و check الزامی
   `preflight.execution=blocked` تولید می‌کند.
6. `environment.python` و `environment.python_compatibility` ثبت می‌شود؛ نسخهٔ
   واقعی Python در `RUN_VPS_VALIDATION.sh`/`preflight.json` ذخیره می‌شود.
7. هیچ کنترل امنیتی حذف نشد و هیچ سرویس/داده/ACL تغییر نکرد.

## ۳. آزمون‌ها

### قبلی و جدید

- ۱۲ آزمون قبلی حفظ شدند.
- ۱۶ آزمون جدید اضافه شد: **مجموع ۲۸ آزمون** در
  `test_al106_preflight.py` و `test_al106_live_adapter.py`.
- هدف‌های جدید:
  - شبیه‌سازی Python قبل از 3.13 با `Path.is_dir/is_file` که keyword را رد
    می‌کنند (آزمون مستقیم خطای واقعی)؛
  - `strategy_bank_inventory` با پوشهٔ واقعی/غیرخالی، گزارش، فایل و symlink؛
  - `rate_guard_inventory` با پوشه/فایل واقعی، unit/timer/process؛
  - symlink، broken symlink، عدم دنبال‌کردن symlink؛
  - پوشهٔ خوانده‌نشونده/PermissionError بدون crash؛
  - فایل با مجوز محدود/PermissionError و symlink در read/tail؛
  - بودجهٔ بایت read/tail؛
  - `build_report` کامل با fixture موقت ZIP/مانیفست/۲۲۹ آزمون/سرویس mocked؛
  - CLI با blocker مورد انتظار که باز هم `preflight.json` و `preflight.md`
    می‌نویسد و traceback ندارد؛
  - readiness inventory، سه زیان متوالی، رژیم، هزینه/spread/slippage/fee،
    BTCUSDT/ETHUSDT/ZECUSDT، recovery و Research/Shadow؛
  - adapter snapshot اتمیک، freshness/staleness، assetهای گم‌شده و symlink.
- **نتیجهٔ واقعی VPS این ۲۸ آزمون در این چت تولید نشد.** فرمان
  `RUN_VPS_VALIDATION.sh` آن را اجرا و در `SUMMARY.md` ثبت می‌کند. micro-test
  بالا فقط رفتار Python 3.11.3 را تأیید کرد، نه کل مجموعه را.

## ۴. دادهٔ زنده و exporter

شواهد تحویل‌شده: `/var/lib/nobitex-shadow-v2` با owner/group
`nobitex-shadow-v2`، mode `0700`; برای `tradercodex`:
`DATA_READABLE=no`، `DATA_SEARCHABLE=no`.

- `data.readable` و `data.freshness` همچنان checkهای الزامی fail-closed هستند؛
  در نتیجهٔ مورد انتظار VPS با این دسترسی، `overall_ok=false` و exit code ۱
  است، نه crash.
- preflight فقط `lstat`/`stat`/فهرست‌کردن محدود می‌کند و محتوای دادهٔ خام را
  نمی‌خواند. `DATA_READABLE=no` یعنی خواندن exporter از دایرکتوری خصوصی با
  کاربر فعلی ممکن نیست؛ باید مالک یکی از روش‌های زیر را تأیید کند.
- **اولویت با exporter موجود است.** `exporter_snapshot_inventory()` فقط نام
  پوشه‌های نامزد exporter/snapshot/shadow/feed را زیر HOME فهرست می‌کند؛
  محتوا را نمی‌خواند و collector تکراری نمی‌سازد.
- اگر exporter موجود خروجی اتمیک ندارد، `al106_live_snapshot_adapter.py`
  آماده است تا فقط یک snapshot کامل و صریح را بخواند:
  - schema مورد انتظار: `al106-live-snapshot-v1`؛
  - فیلدهای `snapshot_at_utc`، `complete=true`،
    `contains_account_data=false` و assetهای BTCUSDT/ETHUSDT/ZECUSDT با
    `orderbook`/`spread`/`liquidity`/`regime`؛
  - freshness پیش‌فرض ۳۰۰ ثانیه و fail-closed؛
  - این adapter collector نیست، به شبکه/صرافی/دایرکتوری خصوصی دست نمی‌زند و
    فقط با `AL106_SNAPSHOT=<path>` در `RUN_VPS_VALIDATION.sh` اجرا می‌شود.
- جداسازی دادهٔ پژوهشی از دادهٔ حساب: adapter فقط snapshot بازار را می‌خواند؛
  `contains_account_data` باید `false` باشد. هیچ اطلاعات محرمانه‌ای وارد گزارش
  نمی‌شود.
- هیچ ACL/chmod/chown/group membership در این تحویل تغییر نکرد.

## ۵. آمادگی پژوهشگر

`researcher.readiness` به‌صورت inventory محدود متنی اضافه شد. این check فقط
وجود کلیدواژه‌ها/الگوها در فایل‌های کوچک AL105 را می‌شمارد و صریحاً
`mentions_are_not_semantic_behavior_proof=true` دارد. موارد پوشش‌داده‌شده:

- یادگیری از نتایج قبلی؛
- شناسهٔ یکتای آزمایش/جلوگیری از تکرار؛
- بررسی علت پس از سه زیان متوالی و ادامه بدون قفل دائمی؛
- انتخاب تطبیقی بر اساس رژیم؛
- BTCUSDT اولویت و پوشش ETHUSDT/ZECUSDT؛
- هزینهٔ واقعی/spread/slippage/fee؛
- گزارش ساعتی/رتبه‌بندی؛
- کنترل منابع/اجرای هم‌زمان/duplicate execution؛
- بازیابی پس از crash؛
- Research/Shadow و سپس Paper Runtime.

`profitability.boundary` صریحاً `independent_forward_proof_observed=false` و
`must_not_claim_profitability=true` دارد. native-paper نوبیتکس به‌عنوان شاهد
جداگانه ذخیره می‌شود و جای AL105 را نمی‌گیرد. **هیچ اثبات سودآوری ادعا
نمی‌شود.** اعداد و ادعاهای AL105 (۲۲۹ آزمون، ۲۱۶۷ معامله، ۶۲۸ سودده، ۱۵۳۹
زیان‌ده، ۱۴۵۳ منفی، انتخابگر ۵ بار تغییر، ۲۷٪ کاهش زیان) تا خواندن log و
رجیستری واقعی روی VPS «تأییدنشده» می‌مانند؛ preflight آن‌ها را از فایل‌ها
می‌سنجد و ادعا را جای اجرا نمی‌پذیرد.

## ۶. مرزهای ثابت

```text
REAL TRADING = OFF
REAL ORDER = FALSE
EXECUTION ALLOWED = FALSE
RESEARCH ONLY = TRUE
PAID API = FALSE
AUTO APPLY = FALSE
PRODUCTION MODIFIED = FALSE
LIVE TRADING ENABLED = FALSE
```

هیچ systemd unit/timer نصب یا فعال نشد؛ `adaptive-v8-premium.service`،
تایمرهای موجود، حساب‌ها، F30، تاریخچه، ریسک، AL104/AL105، Paper Runtime،
queue و allowlist تغییر نکردند. هیچ اتصال Paper Runtime برقرار نشد.

## ۷. دستور جامع اجرای VPS و ساخت بسته

فایل `AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh` را با کاربر `tradercodex`
اجرا کنید (فقط یک فرمان جامع):

```sh
bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

این اسکریپت در یک workspace تازه:

1. بستهٔ اصلاح‌شده را کپی می‌کند؛
2. ۲۸ آزمون را با `python3 -B` اجرا می‌کند؛
3. `SHA256SUMS`/sidecar را از فایل‌های اصلاح‌شده بازتولید و بررسی می‌کند؛
4. ZIP تازهٔ `AL106-FREEMILK-VPS-COMPAT.zip` را می‌سازد، دوباره باز می‌کند،
   `testzip` و SHA-256/اندازه/تعداد entry را ثبت می‌کند؛
5. preflight واقعی را با `--out` تازه اجرا می‌کند؛
6. خروجی‌های `SUMMARY.md`، `AL106-FIXED-PACKAGE.MANIFEST.json`،
   `preflight.json` و `preflight.md` را می‌نویسد.
- exit 0/1 preflight (با blocker داده) قابل قبول است؛ Traceback یا exit 2 یا
  خطای آزمون/build ناموفق است. اسکریپت سرویس/ACL/داده را تغییر نمی‌دهد.

اگر exporter موجود قبلاً snapshot ساخته است، همان فرمان را یک بار با مسیر
snapshot تأییدشده اجرا کنید:

```sh
AL106_SNAPSHOT=/path/to/complete-snapshot.json \
  bash /home/tradercodex/AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh
```

هیچ مسیر حدسی داده یا `/var/lib/nobitex-shadow-v2` را به عنوان snapshot وارد
نکنید؛ فقط خروجی اتمیک exporter تأییدشده.

## ۸. موانع باقی‌ماندهٔ واقعی

1. اجرای واقعی ۲۸ آزمون و preflight روی VPS در این چت انجام نشد (نبود shell).
2. دسترسی `tradercodex` به دادهٔ زنده `DATA_READABLE=no` و
   `DATA_SEARCHABLE=no` است؛ Stage B بدون تأیید مالک ممکن نیست.
3. روش B0 (Existing/ACL/Group/Owner-Runs) و مسیر exporter باید توسط مالک
   تأیید شود.
4. log واقعی ۲۲۹ آزمون AL105 و رجیستری یکپارچهٔ استراتژی‌ها باید در
   preflight خوانده شود؛ تا آن زمان ادعا است.
5. snapshot اتمیک exporter موجود مشاهده نشده؛ adapter آماده است، ولی فعال نشده.
6. Stage C/E نیازمند تأییدهای جداگانه است؛ نصب systemd/timer در این تحویل
   انجام نشد.
7. نسخهٔ دقیق Python VPS باید از `preflight.json`/`SUMMARY.md` خوانده شود؛
   خطا ثابت می‌کند کمتر از 3.13 است.
8. سودآوری مستقل اثبات نشده؛ native paper net تقریبی `-12.42 USDT` و
   `report_status=insufficient_evidence` است و شاهد AL106 مستقل نیست.

## ۹. فایل‌ها و تغییرات این تحویل

- `AL106-FIX-RELEASE/AL106-FREEMILK/al106_preflight.py` — اصلاح سازگاری،
  no-follow، fail-closed، inventoryها، readiness و fatal report.
- `AL106-FIX-RELEASE/AL106-FREEMILK/test_al106_preflight.py` — ۱۲+آزمون‌های
  جدید.
- `AL106-FIX-RELEASE/AL106-FREEMILK/al106_live_snapshot_adapter.py` — adapter
  جدید فقط‌خواندنی.
- `AL106-FIX-RELEASE/AL106-FREEMILK/test_al106_live_adapter.py` — ۴ آزمون adapter.
- `AL106-FIX-RELEASE/AL106-FREEMILK/README.md` و `SAFETY.txt` — به‌روزرسانی
  مرزها و توضیح اصلاح.
- `AL106-FIX-RELEASE/build_revised_package.py` — ساخت SHA256SUMS/SHA256SUMS.sha256،
  ZIP اصلاح‌شده و manifest بیرونی.
- `AL106-FIX-RELEASE/RUN_VPS_VALIDATION.sh` — فرمان جامع VPS.
- `AL106-FIX-RELEASE/REPORT_FA.md` و `HANDOFF.md` — گزارش و تحویل.
- `AL106-FIX-RELEASE/ACTIVATION_AND_ROLLBACK.md` — دستور فعال‌سازی/بازگشت.

**SHA-256 بستهٔ اصلاح‌شده:** پس از اجرای builder روی VPS، مقدار دقیق آن در
`AL106-FIXED-PACKAGE.MANIFEST.json` و
`AL106-FREEMILK-VPS-COMPAT.zip.sha256` در همان workspace ثبت می‌شود. تا آن
زمان هیچ SHA حدسی اعلام نمی‌شود. اندازه/هش ZIP اصلی (`51604` /
`b24c73d9...`) دست‌نخورده است.
