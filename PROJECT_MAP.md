# نقشه پروژه Quant Lab

> یک صفحه برای اینکه بدانی هر چیز کجاست، در چه وضعی است و کار بعدی چیست.
> آخرین بازبینی: 2026-12-18 (پس از تمیزکاری مرحله ۱). هر بار که پوشه‌ای اضافه، حذف یا تمام شد، این فایل را به‌روز کن.

وضعیت‌ها: **فعال** = استفاده و تست می‌شود · **ناقص** = هست ولی جایی استفاده نمی‌شود یا تست ندارد · **تمام‌شده** · **قدیمی** = باقی‌مانده از نسخه‌های قبل، کاندید حذف.

## ۱. لایه‌ها و قاعده وابستگی

```
research/<idea>/   ──►  src/ (هسته)  ◄──  scripts/ (ابزار)  ──►  dist/ (داشبورد)
        ▲                                                         ▲
        └──────────── .claude/agents (edge, supervisor) ──────────┘
```

- هسته (`src/`) به هیچ‌چیز بیرون از خودش وابسته نیست.
- تحقیق از هسته استفاده می‌کند؛ قابلیت تازه (شورت، stop، …) در `src/` با تست اضافه می‌شود، نه داخل پوشه تحقیق.
- داشبورد فقط خروجی‌ها را نمایش می‌دهد؛ منطق محاسبه در پایتون است.

## ۲. هسته — `src/`

| فایل | نقش | وضعیت | تست |
|---|---|---|---|
| `backtest.py` | تنها موتور بک‌تست: long/flat، اجرای `open_next` یا `close`، کارمزد و لغزش در لحظه fill | فعال | `test_backtest_execution.py`, `test_backtest_properties.py` |
| `strategy.py`, `indicators.py` | نمونه SMA crossover و اندیکاتورها | فعال (نمونه) | غیرمستقیم در تست خواص |
| `optimization.py` | grid search روی موتور | ناقص — هیچ‌جا استفاده نمی‌شود، تست ندارد، تقسیم زمانی ندارد | — |
| `data_loader.py`, `data_quality.py` | بارگذاری داده و کنترل کیفیت | فعال | `test_data_pipeline.py` |
| `data_import.py`, `data_export.py` | ورود/خروج CSV برای داشبورد | فعال | `test_data_pipeline.py` |
| `modules/dukascopy.py` | دانلود bid/ask از Dukascopy | فعال | `test_data_pipeline.py` |
| `modules/data_sources.py` | لایه منابع داده | ناقص — هیچ‌جا import نمی‌شود | — |
| `modules/execution.py` | ساختار `Order` | ناقص — استفاده نمی‌شود، به موتور وصل نیست | — |
| `modules/risk_management.py`, `modules/monitoring.py` | مدیریت ریسک و مانیتورینگ | ناقص — استفاده نمی‌شود، تست ندارد | — |

**محدودیت موتور:** شورت، stop/limit، حد سود، چنددارایی، اندازه قرارداد و تبدیل ارز پشتیبانی نمی‌شوند.

## ۳. تحقیق — `research/`

| ایده | وضعیت | تصمیم |
|---|---|---|
| `gld_overnight/` | تمام‌شده | رد — بعد از هزینه از buy-and-hold بهتر نشد (`SPEC.md`) |
| `ssrn/` | فعال — ایجنت `ssrn` و `scripts/ssrn_search.py`, `scripts/ssrn_paper.py` | ۱۵ ایده رتبه‌بندی‌شده در `ideas.md`؛ هیچ‌کدام هنوز تست نشده. ادعای مقاله نتیجه ما نیست |

قالب هر ایده: `SPEC.md` (قوانین و معیار قبولی پیش از دیدن داده) · `get_data.py` · `analyze.py` · `out/`.

## ۴. ابزار — `scripts/` و فایل‌های ریشه

| فایل | نقش | وضعیت |
|---|---|---|
| `dashboard_server.py` + `Run Dashboard.cmd` | سرور داشبورد روی `127.0.0.1:8502` و API دانلود | فعال |
| `get_data.py`, `dukascopy_app.py` + `Download Data.cmd`, `Dukascopy Downloader.pyw` | دانلود و QC داده Dukascopy | فعال |
| `get_histdata.py` | دانلود داده ۱ دقیقه‌ای HistData | فعال |
| `ssrn_search.py`, `ssrn_paper.py` | جست‌وجوی مقاله از Crossref/arXiv/OpenAlex برای ایجنت SSRN | فعال، تست ندارد |
| `Dashboard Launcher.pyw` | لانچر ویندوزی | فعال |

## ۵. داشبورد — `dist/`

| صفحه | منبع داده |
|---|---|
| `data.html` | داده واقعی از `data_report.js` (با `scripts/get_data.py` ساخته می‌شود و در git نیست؛ بدون آن صفحه خطای 404 می‌دهد) |
| `edge.html` | دفتر ثبت ایده‌ها و تصمیم‌ها |
| `index`, `equity`, `trades`, `risk` | **داده نمایشی (demo)** — عددها نتیجه موتور نیستند |
| `method`, `agents` | مستندات روش و ایجنت‌ها |
| `coins`, `puzzles` | تمرین احتمال، جدا از بک‌تست |

## ۶. ایجنت‌ها و قواعد

| فایل | نقش |
|---|---|
| `AGENTS.md` | قواعد الزامی بک‌تست برای همه ایجنت‌ها |
| `.claude/agents/edge.md` | بردن یک ایده تا تصمیم و ثبت در `dist/edge.html` و `research/ssrn/lessons.md` |
| `.claude/agents/ssrn.md` | جست‌وجو و رتبه‌بندی ایده از مقالات در `research/ssrn/ideas.md` |
| `.claude/agents/supervisor.md`, `.claude/skills/supervise` | بازبینی کار ایجنت‌های دیگر |
| `benchmarks/` | آزمون ایجنت‌ها با تست‌های عمداً خراب (بیرون از `pytest.ini`) |

## ۷. قدیمی

حذف‌شده در مرحله ۱: `static/fix_modules.py`, `static/write_modules.py` (مسیر ویندوزی ثابت) و `graphify-out/` (نقشه نسخه Streamlit حذف‌شده). `README.md` بازنویسی شد.
باقی‌مانده: `static/architecture_ref.png` (تصویر مرجع، جایی ارجاع نشده).

## ۸. مسیر بزرگ‌کردن پروژه (به ترتیب)

1. ~~**تمیزکاری:** merge شاخه `ssrn-research-agent`؛ حذف موارد قدیمی؛ به‌روزکردن `README.md`.~~ انجام شد.
2. **هسته کامل‌تر:** شورت، stop و حد سود، اندازه قرارداد و هزینه دوطرفه در `backtest.py`، هرکدام با تست جواب‌معلوم (طبق `AGENTS.md`). یا وصل‌کردن `execution.py` و `risk_management.py` به موتور، یا حذفشان.
3. **چارچوب تحقیق قابل تکرار:** یک ابزار مشترک برای تقسیم زمانی، walk-forward، معیار پوچ و فشار هزینه تا هر ایده جدید فقط `SPEC.md` و قوانینش را بنویسد. `optimization.py` باید روی همین تقسیم زمانی کار کند.
4. **داشبورد واقعی:** صفحه‌های `index/equity/trades/risk` خروجی واقعی آخرین تحقیق را بخوانند، نه demo.
5. **CI:** اجرای خودکار `pytest` روی هر push در GitHub Actions.
6. **چند ایده موازی:** هر ایده در شاخه و جلسه خودش، با ثبت نهایی در `edge.html` و `research/ssrn/lessons.md`.

## ۹. اجرا

```bash
pip install -r requirements.txt pytest
python3 -m pytest -q
python3 scripts/dashboard_server.py 8502
```
