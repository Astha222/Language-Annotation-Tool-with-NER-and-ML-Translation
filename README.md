# Language Annotation Tool

Detect the **named entities** in text and documents and **translate** them, with open-source models that run on your own
machine. Upload a PDF, Word, Excel or PowerPoint file (or paste text), get people / organizations / locations
highlighted and a translation into Hindi, French, Spanish, German, Chinese, Arabic, Japanese, Russian or English, keep a
private history, and export everything.

* **Open source (MIT)** - and open by default: no API key, no quota, and your text never leaves your computer.
  A cloud translator (Azure) can be plugged in for speed and quality.
* **Documents, not just sentences** - PDF, DOCX, XLSX, PPTX, ODT/ODS/ODP, CSV/TSV, TXT/MD, JSON, XML, HTML. Long files run
  as background jobs with a progress bar and a Cancel button.
* **Measured, not promised** - [`evaluation/`](evaluation/) scores the models on public benchmarks;
  results and their limits are in [`evaluation/RESULTS.md`](evaluation/RESULTS.md).

## Contents

[Features](#features) · [Requirements](#requirements) · [Quick start](#quick-start) · [Configuration](#configuration) · [Accounts and access](#accounts-and-access) ·
[Changing or adding an NER model](#changing-or-adding-an-ner-model) · [Sentiment analysis](#sentiment-analysis) · [Deploying](#deploying-backend-on-an-oracle-cloud-vm-frontend-on-vercel) · [Translation providers](#translation-providers) · [Documents](#documents) · [Accuracy](#accuracy) · [Project layout](#project-layout) ·
[Development](#development) · [Known limitations](#known-limitations) · [License](#license)

## Features

| | |
|---|---|
| Named-entity recognition | People, organizations and locations, with confidence scores (dates are not detected) |
| Translation | 9 languages in any direction; offline open models by default, Azure optional |
| Language detection | Automatic, or choose the source language yourself |
| Documents | Upload, extract text (PDF line-break repair included), analyse and translate as a background job |
| Sentiment analysis | Positive / neutral / negative for the whole text and for each sentence, with a *mixed* flag; correct the labels by hand on the Annotate and Review pages; saved and exported (typed text only for now, not uploaded documents) |
| Entity correction | Fix the model's entities by hand, one sentence at a time (change, add, remove, mark as doubtful, new labels), on the Annotate and Review pages |
| History and export | Per-user history; export to JSON, CSV, Excel, TXT, XML or PDF; training formats CoNLL/BIO and JSONL |
| Accounts | Registration, login (JWT), per-user data; the admin approves accounts and chooses what each one can do; co-admins chosen by the admin; rented IDs with limits, paid online (Razorpay) in one payment or installments; failed-login limit |

## Requirements

* **Python 3.10+** and **Node.js 20+**
* **MongoDB** (stores each annotation's entities) - e.g. `docker run -d -p 27017:27017 mongo`
* **PostgreSQL**, *or* SQLite for a no-setup trial (`POSTGRES_URL=sqlite:///./annotationtool.db`)
* A CPU is enough. Plan for **about 3 GB of disk** for the models and **4 GB of RAM** (8 GB is comfortable).
  The models download on first use: entity models about 1.5 GB, Hindi translation about 1.8 GB (both directions),
  every other language about 0.3 GB per direction.

## Quick start

```bash
git clone <this repository>
cd Language-Annotation-Tool-with-NER-and-ML-Translation-main

# 1. backend
cd backend
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env                  # then edit .env: at least POSTGRES_URL (or SQLite), JWT_SECRET, ADMIN_USERNAME and ADMIN_PASSWORD
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload

# 2. frontend (new terminal)
cd frontend
npm install
npx expo start --web --port 8081
```

Open <http://localhost:8081> and log in as the admin (`ADMIN_USERNAME`). Other people can register: a *normal account* works at once (with a daily limit), a *rented ID* waits for the admin's approval (see [Accounts and access](#accounts-and-access)). API docs: <http://localhost:8000/docs>.
On Windows, `start-project.ps1` starts MongoDB/PostgreSQL checks, the backend and the frontend in one go.

The first translation or entity request downloads its models and can take a few minutes; later requests are fast.
While a step takes longer than 8 seconds, the page says so under the button.

**With Docker (everything on one laptop):** `docker compose up --build` starts PostgreSQL, MongoDB, the backend (port 8000) and the frontend (port 8081).
`backend/.env` is not used inside the containers: copy [`.env.example`](.env.example) to `.env` next to `docker-compose.yml` and set `ADMIN_USERNAME` and `ADMIN_PASSWORD`
(without an admin nobody can approve accounts), and the key for Azure translation. Without a key only the offline models translate, and the first request for each language downloads its model (1-2 minutes on a slow
connection; give Docker Desktop at least 6 GB of memory). This compose file publishes the databases and is for a laptop only; for a server use
[`deploy/oracle/`](deploy/oracle/README.md).

## Configuration

Everything is set in `backend/.env`; [`backend/.env.example`](backend/.env.example) documents every option. The important ones:

| Setting | Purpose |
|---|---|
| `POSTGRES_URL`, `MONGO_URL` | Databases |
| `JWT_SECRET` | Login token secret - generate one: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `ADMIN_EMAIL` | **The one and only admin** is the account named by `ADMIN_USERNAME`; if it is empty, nobody is admin. The account is created at startup with `ADMIN_PASSWORD` (8-72 bytes; the email is optional). If the username is already registered, that account becomes admin only when `ADMIN_PASSWORD` is its password; otherwise the server logs an error and changes no role. Once the admin is in place, any other admin becomes a normal user. The admin panel and the API cannot create or promote another admin, and nobody can register the admin's username or email. Changing `ADMIN_PASSWORD` does not change an existing admin's password: change it in *My Access*, or run `python reset_admin_password.py` to set it to `ADMIN_PASSWORD` (Docker: the container reads `.env` only when it is created, so run `docker compose up -d backend` after editing it, then `docker compose exec backend python reset_admin_password.py`). These settings belong to one installation: anyone who clones the repository gets their own database and their own admin, never access to yours |
| `OPEN_REGISTRATION_POLICY`, `OPEN_REGISTRATION_EXTRAS` | What a *normal account* can do as soon as it registers: a policy (`none`, `viewer`, `ner`, `translate`, `annotator`; default `annotator`) and extras (default `documents.upload,export.use`). `none` makes every new account wait for the admin's approval, as before 6 Dec. A wrong value is logged and means no access |
| `NORMAL_DAILY_MAX_ANALYSES`, `NORMAL_DAILY_MAX_CHARS` | Daily limit of a normal account per India-time day (default 50 analyses and 200,000 characters; `0` = no limit). Rented IDs have their own limits; the admin and co-admins have none |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Online payment of rented IDs through Razorpay (see [Paying for a rented ID](#paying-for-a-rented-id)). Without the keys the admin marks payments by hand. `rzp_test_` keys take pretend payments only |
| `RENT_GRACE_DAYS`, `RENT_NOTICE_DAYS` | Days a later installment may be late before the ID is paused (default 3), and days before a due date that the user sees a notice (default 3) |
| `LOGIN_MAX_FAILURES`, `LOGIN_MAX_FAILURES_PER_IP`, `LOGIN_WINDOW_SECONDS` | Failed-login limit: after 5 wrong passwords for one username from one address, or 30 from one address, that address waits until 15 minutes have passed since the oldest failure (also with the right password). Counted in the server's memory. Behind a reverse proxy set `FORWARDED_ALLOW_IPS` so the server sees each visitor's address (the deploy files do this) |
| `TRANSLATION_PROVIDERS` | Which translators to use, in order (default `azure,local`) |
| `AZURE_TRANSLATOR_KEY`, `AZURE_TRANSLATOR_REGION` | Optional Azure AI Translator |
| `LOCAL_MT_BEAMS` | Offline translation quality/speed (1 = fastest, 4 = best) |
| `CORS_ORIGINS` | Browser origins allowed to call the API |
| `FILE_DIR`, `SHARED_FILES_MAX_GB` | Where the files the admin shares are kept (default `backend/shared_files`; back it up with the database) and their total size limit (default 5 GB) |

Check which translators work from your machine: `cd backend && python check_translation.py`.

## Accounts and access

Every account has only the access the administrator gives it (least privilege). The server checks this on every request; the page only hides what is not allowed.

* **Set `ADMIN_USERNAME` and `ADMIN_PASSWORD` first** (see above).
* **Two kinds of account**, chosen on the register page:
  * a **normal account** works at once with `OPEN_REGISTRATION_POLICY` and `OPEN_REGISTRATION_EXTRAS` (default: Annotator with upload and export) and has a
    **daily limit** (`NORMAL_DAILY_MAX_ANALYSES`, `NORMAL_DAILY_MAX_CHARS`; it starts again at midnight India time; *My Access* shows today's usage). The admin can still
    give it tasks, see its activity, change its access or disable it;
  * a **rented ID** waits (Admin Panel shows *Rented ID requested*): registering sends a rental request with the days asked for, and the admin approves it with an end
    date, limits and a policy (*Rent Requests*).
  With `OPEN_REGISTRATION_POLICY=none` every new account waits for approval (Admin Panel > Users & IDs > *Waiting for approval* > *Approve...*).
  **Upgrading:** accounts that were still waiting under the old rule become normal accounts once, at the first start; not those with a rental request, disabled
  ones, or ones the admin gave access to and then set to No access.
* **Policies:** *Viewer* (can only see files and work the admin shares), *NER only*, *Translate only* (both can save and see their own results) and *Annotator* (both features, plus editing,
  reviewing and deleting own annotations, and tasks). **Upload and export are off in every policy**; the admin can turn each one on for an account (not for a Viewer).
  *See items shared by the admin* is also an extra for every policy except Viewer, which already has it, and *Download shared files* needs it. Both are off by default.
  *Work on tasks* is an extra for NER only and Translate only (off by default); Annotator has it and Viewer cannot have it.
  The rules are in [`backend/access_policy.py`](backend/access_policy.py).
* **Upgrading:** accounts that already exist keep what they could do (Annotator with upload and export, but no shared files; Annotator includes tasks, which reach a user only when the admin gives them). Review them in the admin panel. An ID that was
  revoked by an older version is stored as a normal account, so it keeps access too: check the rental log and set those accounts to *No access*. Back up the database first.
* **Rented IDs** also have an end date, and an analysis limit if their policy allows NER or translation. Each successful NER or translation counts as one analysis, saved or not
  (a document with both counts as two), and its characters count the same way. Usage is taken before the work starts, so requests sent at the same time
  cannot pass the limit, and it is given back if the work fails or is cancelled. Each analysis can be saved once as a new entry.
* **Expired** IDs can log in, see their status and ask for a renewal. **Suspended** and **revoked** IDs only see their status. A revoked ID opens again only with a new rental.
  When the admin takes access away, that account's running document jobs stop.

### Paying for a rented ID

* When the admin approves a rental (Rent / Renew, Approve, or Generate Rental ID) they choose **one payment or 2-12 installments**. The amount is split equally
  (the paise that do not divide go to the first installment) and the admin may change each part. Installment 1 is due at the start; the others are spread
  evenly over the days (30 days in 3 parts: day 0, 10 and 20). An extension is paid from the old end date, so the paid period keeps running.
* **The ID starts only after installment 1 is paid** (state `unpaid`, shown as *Payment due*). A later installment shows a notice `RENT_NOTICE_DAYS` before its
  due date; once due, the user has `RENT_GRACE_DAYS` more days, then the ID is paused until it is paid. Paying opens it at once.
* **Online payment (Razorpay)**: *My Access* lists every installment with a *Pay* button. The server creates a Razorpay order for the installment's amount
  (the browser never chooses the amount; one order per installment, so it cannot be paid twice), Razorpay Checkout takes UPI, card or net banking, and the
  server records the payment only with Razorpay's signature (HMAC-SHA256 with the key secret). With `RAZORPAY_WEBHOOK_SECRET` set and a webhook
  (`https://<API_DOMAIN>/api/payments/razorpay/webhook`, events `payment.captured` and `order.paid`) the payment is also recorded when the browser closes too early.
  Paid installments have a printable receipt. Card and UPI details never reach this app. Razorpay's automatic capture must stay on (the default).
* **Cash or free**: the admin ticks *Paid already* when giving the rental, or uses *Admin Panel > Payments > Mark paid* (and can undo only their own mark;
  online payments are refunded in the Razorpay dashboard). A rental of ₹0 has nothing to pay. Rentals from before this feature keep their *Paid* flag as it was.
* *Admin Panel > Payments* shows what came in, what is due and what is overdue. A fresh rental cancels the unpaid installments of the previous one; revoking cancels them too.
* **Activity log** (table `activity_logs`): who did what and when, with languages and sizes. It never stores text, results or file names.
  User activity is deleted after 180 days and admin actions after one year (at startup and once a day). The last login is kept with the account.
  Registration and *My Access* tell users what the admin can see. The admin's list of saved work shows previews of up to 200 characters.
  **Opening the full text** is read-only and logged first: if the log entry cannot be saved, the text is not shown.
* **User details** (Admin Panel > click a username): status, last login, groups, usage and activity for chosen dates (whole days in Indian time), and saved work.
* **Co-admins:** the admin (the *owner*) can make an account a co-admin (Admin Panel > Users & IDs > *Make co-admin*) and remove that at any time; it works from the account's next request.
  A co-admin uses the admin panel for normal accounts (approve, access, rentals, groups, files, tasks, shared work) but cannot open or change the owner's account or any
  co-admin's account (its own included, so nobody reviews their own work), cannot see their saved texts, and cannot make co-admins. Its actions are logged under its own name.
  A co-admin's role stays *user*, so restarting the server keeps it; disabling the account ends it.
* **Passwords:** every account can change its own password in *My Access*; that ends every other login of the account.
* **Account control:** *Force logout* ends all logins of an account (the user can log in again). *Disable* stops logins, keeps all data, and can have a reason that only
  the admin sees. *Delete* removes the account and its saved work for ever, and the server asks for the exact username (`confirm_username`).
* **Groups** (Admin Panel > Groups) are lists of users for sending files, tasks and shared work to them. A user can be in several groups. **A group gives no permission**,
  users cannot see groups, the admin cannot be a member, and deleting a group keeps its members and their data.
* **Shared files** (Admin Panel > Files): the admin stores a file (the same types as documents, at most 50 MB) with a title, and sends it to chosen users, groups or all users.
  Sending gives no permission: a user gets the file only if their account may see shared files, and the preview lists who will and will not get it, with the reason.
  If the list changes between the preview and *Send*, nothing is sent and a new preview is shown. Only the people listed get it; users who join a group or register later do not.
  Each sending says what its users may do: view the text (always), analyse it, download the original. Analysing also needs NER or translation in the account, and
  downloading needs *Download shared files*. A sending can end on a chosen day (Indian time). The admin can end a sending, remove one person, or delete the file.
  Leaving a group, or deleting it, ends what came through that group; direct sendings stay. **What a user analysed is saved in their History with the text, and stays
  there when access ends.** Files with no readable text (for example scanned PDFs) can only be downloaded. Downloads are always saved as files, never opened in the browser.
  Users see only their own files, never the other recipients; the activity log records views, downloads and analyses, without file names.
* **Tasks** (Admin Panel > Tasks): the admin makes a task (a title, instructions, *find entities*, *translate* or both, and a text of at most 100,000
  characters, pasted or copied from a library file) with an optional last day, and gives it to chosen users, groups or all users, with the same preview as files.
  Each user gets their own copy, under *My Tasks*. A task gives no permission: the account needs *Work on tasks* and the features the task uses.
  The user runs the analysis (a rented ID counts it as usage, and the result is also saved in their History), removes or adds entities, corrects the
  translation, saves and submits. Two windows cannot overwrite each other's work. Work submitted after the last day is marked late, but accepted.
  The admin opens the work (logged first, like the full text of saved work), then approves it, which is final, or sends it back with a comment.
  Leaving a group does not take a task away; the admin can remove a user from a task, cancel the task (users no longer see it) or delete it.
  *Download status (CSV)* lists each user's progress, without the text. The admin has no *My Tasks* and no *Shared with me*: the Admin Panel shows everything.
* **Shared work** (Admin Panel > Shared work): the admin presses *Share as example* on saved work in All Outputs, or on approved task work, and a
  read-only **copy** is made (taking it is logged on the author's account first). Later changes to the original do not change the copy; deleting the
  author's account deletes it. It is sent like a file (users, groups, all users, preview, last day, end, remove a person) and needs *See items
  shared by the admin*. Users find it under *Shared with me*: text, entities and translation in pages. The author's name is hidden unless the admin
  shows it. A share can allow *Copy into their History* (off by default; needs *Save own annotations*; once per item; it is not an analysis, so a
  rented ID uses no usage), and a copy in the History stays when access ends. Authors see in *My Access* how many people see their work, never who.
* **Export** is a feature that can be switched off, not copy protection: people can still copy what they are allowed to see.

## Changing or adding an NER model

Which entity-recognition model each language uses is **data, not code**: it is listed in [`backend/ner_models.json`](backend/ner_models.json)
(`models` = what is available, with licence and measured accuracy; `routes` = which model each language uses). Today:

| Route | Languages | Model | Licence |
|---|---|---|---|
| `en` | English | `english-b-nofin` (a distilroberta-base student, decision D1); falls back to `english-bert-base` if its weights cannot be loaded | Apache-2.0 base; see THIRD_PARTY_NOTICES |
| `indic` | Hindi and eight other Indian languages | `indic-indicbert-hi` | CC0-1.0 |
| `*` | every other language (French, Spanish, German, Russian, Chinese, Arabic, Japanese, ...) | `multi-davlan-hrl` (decision D2(a)) | AFL-3.0 |

See what the running server uses with `GET /health/models` (`ner_routes`, `ner_fallbacks`), or without starting it: `python backend/ner_registry.py`.

**Switch a default** (the first two need no code change):

1. In `backend/.env`: `NER_MODEL_EN=english-bert-base` (or `NER_MODEL_HI`, `NER_MODEL_MULTI`). The value can be a name from the registry,
   a Hugging Face model id, or a local folder.
2. For one language, or to keep your choices in your own file: write a file shaped like `ner_models.json` and set `NER_MODELS_FILE=<that file>` in `.env`.
   Its `models` are added to the bundled ones and its `routes` replace the bundled ones, for example `{"routes": {"fr": "my-french-model"}}` sends only French to another model.
3. Edit `routes` in `backend/ner_models.json` itself (changes the default for everyone).

**Add a model you fine-tuned** (a Hugging Face token-classification model with PER/ORG/LOC labels, optionally MISC):

1. Train it (for example with `training/distill.py`) and keep the `best` folder, or upload it to the Hugging Face Hub.
2. Measure it on the frozen test sets before it becomes a default, for example
   `python evaluation/run_all.py --models "mymodel=<folder or id>" --datasets wnut2017,btc,uner_en_ewt --full`, and compare with the model it would replace in `evaluation/RESULTS.md`.
3. Add it under `models` (`source` = the folder or id, plus `licence`, `evidence` and an optional `fallback`), then point a route at it (see above). Restart the backend.
4. Record the licence of the weights and of the training data in `THIRD_PARTY_NOTICES.md`.

If a model cannot be loaded (folder missing, repository not found, no internet) and it has a `fallback`, the app logs a warning, uses the fallback and shows it in
`/health/models`; without a `fallback` the request fails with the error. Cached entity results are keyed by the model that really answered, so switching
models never shows another model's old results. Each loaded model takes about 1 GB of memory; `NER_MAX_MODELS` (default 2) limits how many stay loaded.
**Models that run code from their own repository.** Otter (`multi-otter`, Apache-2.0) is better on lower-case text (Spanish 0.70, French 0.69 against 0.36 and 0.46 for the default), but it
is not a normal Hugging Face NER model: loading it runs Python code that lives in the model's repository (`trust_remote_code`). The project allows this only under strict rules: the registry entry must say
`"trust_remote_code": true` and pin a full 40-character `revision` (the commit that was reviewed, never a branch), a model given only by a Hugging Face id or a folder never gets remote code, and
`NER_ALLOW_REMOTE_CODE=0` in `.env` switches all such models off. It is registered but **not used for any language yet** (routing waits for the in-house mixed test set); to try it for Spanish add
`{"routes": {"es": "multi-otter"}}` to your `NER_MODELS_FILE`. Before trusting a new revision, read its code and put the new hash in the registry.

**Faster CPU inference with ONNX.** An ONNX build of a model (made with `backend/export_onnx_ner.py <model id or folder>`; the fp32 file gives identical predictions and was 1.7-1.9x faster, the INT8 file is smaller but lost accuracy on one test set)
belongs to ONE model. Attach it to that model's registry entry: `"onnx_dir": "models/my-model-onnx"` (relative to `backend/`, or an absolute path) and optionally `"onnx_file"` (default `model.onnx`, the fp32 build).
It then serves every language that uses the model. If the file is missing or cannot be loaded (for example `onnxruntime` is not installed) the app logs a warning and uses the normal model, so a request never fails because of it.
The export script records the source model in `export_info.json` and the app **refuses an export made from a different model**. The old setting `NER_ONNX_DIR` / `NER_ONNX_FILE` still works for English, but it does not say
which model it belongs to, so it is deprecated (a warning is logged; folders without `export_info.json` cannot be checked): when you change the English model, export the new one again and use the registry instead.
`GET /health/models` (`ner_onnx`) shows which loaded models run from an ONNX build.

## Sentiment analysis

The **Sentiment** button (permission `sentiment.run`, part of the Annotator policy) labels the text and each sentence as positive, neutral or negative
(`POST /api/sentiment`, `backend/sentiment.py`). Sentences are split with the same rule as the entity editor; the overall label is the length-weighted average
of the sentence probabilities, and *mixed* means at least one sentence is clearly positive (>= 0.6) and one clearly negative. Corrections are stored with the
annotation (`sentiment` field, `manual: true`) and appear in every export. Editing the text drops a saved sentiment, because its sentence offsets would be wrong.

Models are chosen in [`backend/sentiment_models.json`](backend/sentiment_models.json) like the NER registry (`SENTIMENT_MODEL` / `SENTIMENT_MODELS_FILE` override it). Both are Apache-2.0 and pinned to a commit:

| Route | Model | Measured (polar accuracy, positive vs negative, chance = 0.50) |
|---|---|---|
| `en` | `clapAI/modernBERT-base-multilingual-sentiment` | 0.93 on English product reviews (lxyuan 0.83) |
| `*` (all other languages) | `lxyuan/distilbert-base-multilingual-cased-sentiments-student` | IndicSentiment reviews: gu 0.74, ur 0.73, bn 0.72, mr 0.72, kn 0.70, ml 0.69, pa 0.68, hi 0.68 (beta); ta 0.65, as 0.62, te 0.56, bd 0.51, or 0.49 (experimental, shown with a warning); tweets ar 0.79, fr 0.80, es 0.78, de 0.75 |

Caveats: lxyuan almost never answers *neutral* (three-label macro-F1 on tweets only 0.36-0.47); clapAI is at chance level on the Indian languages, which is why it is used for English only;
no language has a three-label test or a native-speaker check yet, so none is "stable". Details: `evaluation/RESULTS.md`, "Sentiment"; rerun with `python evaluation/eval_sentiment.py`.

## Deploying: backend on an Oracle Cloud VM, frontend on Vercel

The backend (FastAPI + the models) needs a long-running server with about 3-5 GB of memory; the frontend is a static website. Both are hosted free of charge:

**1. Backend: Oracle Cloud "Always Free" Arm VM** (2 OCPUs, 12 GB) with Docker Compose: the backend, PostgreSQL, MongoDB and Caddy for HTTPS.
Step-by-step guide, compose file and setup script: [`deploy/oracle/`](deploy/oracle/README.md). The backend image must install the CPU build of PyTorch
(`pip install torch --index-url https://download.pytorch.org/whl/cpu`, as the CI does) and run one worker.

**2. Frontend: Vercel.** Import the repository and set **Root Directory** to `frontend`; `frontend/vercel.json` sets the build (`npm run build:web` =
`expo export --platform web`), the `dist` output and the rewrite to the single page. Set the environment variable `EXPO_PUBLIC_API_URL` to the backend's
HTTPS address (e.g. `https://129-154-1-2.sslip.io`, no trailing slash). It is built into the JavaScript, so **redeploy the frontend after changing it**.
The backend must be HTTPS: browsers block calls from an `https://` page to an `http://` API.

**3. Connect them:** put the Vercel production address (today `https://annotation-tool-chi-eight.vercel.app`) into the backend's `CORS_ORIGINS` and restart
the backend. That is all most setups need. Only if Vercel preview deployments (each with its own address) must reach the backend, `CORS_ORIGIN_REGEX` can
allow a pattern tied to the team name, e.g. `^https://annotation-tool-[a-z0-9-]+-annotation-tool1\.vercel\.app$`. No pattern on `vercel.app` is airtight, because anyone can name a
Vercel project so that its address matches; the risk is limited because logins use a Bearer token, not cookies. Never use `.*`.

Other hosts work too: the backend reads `POSTGRES_URL` or `DATABASE_URL` (the name Railway, Render and Heroku use; `postgres://` is converted, and a URL without a driver uses psycopg2), and must
listen on `0.0.0.0`. Free plans of Render, Koyeb and Railway (about 0.5 GB of memory when checked on 2026-11-26) are too small for the models, and
Hugging Face Docker Spaces need a paid plan.

## Translation providers

`TRANSLATION_PROVIDERS` is an ordered list; the first provider that works translates each piece of text, and a provider
that fails is skipped for a while.

| Provider | Quality | Speed | Cost / limits | Privacy |
|---|---|---|---|---|
| `azure` - Azure AI Translator | Best of the four, in our tests (see [results](evaluation/RESULTS.md)) | Fast | Your own key; the free tier is limited (about 2 M characters/month and an hourly rate cap, per Microsoft - check current terms) | Text is sent to Microsoft |
| `local` - open-source models | Good for the 11 Indian languages (IndicTrans2, close to Azure); acceptable for European languages (Marian); weaker for Arabic, Chinese, Japanese | About 30-60 characters/second on a laptop CPU | Free, unlimited | **Text stays on your machine** |
| `google` - unofficial endpoint | Good | Fast until throttled | Rate-limited, unofficial: use at your own risk | Text is sent to Google |
| `mymemory` | Fair | Slow | About 5,000 characters/day | Text is sent to MyMemory |
| `gemini` - Google Gemini (LLM) | Not yet measured in our tests | Depends on the model and the rate limit | `GEMINI_API_KEY`; Google AI Studio has a free tier with lower rate limits | Text is sent to Google; **on the free tier Google may use it to improve its products and people may read it** |
| `claude` - Anthropic Claude (LLM) | Not yet measured in our tests | Depends on the model | `ANTHROPIC_API_KEY`; paid per token, no free tier | Text is sent to Anthropic; API data is not used for training by default |

The default `azure,local` uses Azure when you set a key and quietly falls back to the offline models otherwise. For a fully
offline setup use `TRANSLATION_PROVIDERS=local`. Offline translation between English and the 11 Indian languages (Hindi, Marathi,
Bengali, Assamese, Odia, Punjabi, Gujarati, Tamil, Telugu, Kannada, Malayalam) uses the MIT-licensed IndicTrans2 distilled models,
one per direction for all 11 (about 0.9 GB each); they ship their own Python code, so the exact reviewed commits are pinned
(see [SECURITY.md](SECURITY.md)). Set `LOCAL_INDICTRANS=0` to refuse that (Hindi then uses Marian; the other Indian languages need Azure).

## Large language models (optional): Gemini and Claude

Nothing here is used unless you add a key to `backend/.env`; without one the tool works as before. `backend/llm_provider.py`
asks the model for JSON that must match a schema, and finds every entity it returns in the text, so entities get exact character
offsets like those of the NER models.

| Setting | Meaning |
|---|---|
| `GEMINI_API_KEY` | Key from [Google AI Studio](https://aistudio.google.com) ("Get API key"). The free tier needs no card, but it has lower rate limits, and Google may use the text and answers to improve its products: do not send sensitive or personal data on it. |
| `GEMINI_MODEL` | Default `gemini-3.5-flash-lite` (on the free tier when this was written) |
| `ANTHROPIC_API_KEY` | Key from the Claude Console (paid; no free tier) |
| `CLAUDE_MODEL` | Default `claude-opus-5-5`; `claude-haiku-5-5` is the cheapest Claude model |
| `LLM_PROVIDERS` | Which configured LLM is used first for entities and suggestions; default `gemini,claude` |
| `LLM_TIMEOUT` | Seconds per request; default 60 |
| `LLM_ASSIST` | Who sees "AI Tag" and "Ask AI" in the correction editor: `off`, `admins` (default: owner and co-admins) or `all` (every account that may run NER; counted in its daily or rental limit) |

What they are used for:

* **Translation:** add `gemini` or `claude` to `TRANSLATION_PROVIDERS`, for example `azure,gemini,local`.
* **Correction editor:** "AI Tag" replaces the entities of the current line, sentence, row or cell with the LLM's; "Ask AI" lists
  suggested corrections (add, change type, remove) with a reason, and the person accepts or skips each one (Undo works as usual).
* **Measuring entity recognition:** `python evaluation/run_all.py --models "app,gemini=llm:gemini" --datasets wnut2017 --n 200`
  scores the LLM on the same test sets and with the same code as our models (see `evaluation/llm_adapter.py`). The sentences go
  in batches of 16 per request, and rate limits are waited out.

`GET /health/models` shows under `llm` which LLMs have a key and which model they use (never the key itself). Never put a key in
the frontend or in Vercel: it would be visible to every visitor.

## Documents

Supported: **PDF** (text-based), **DOCX**, **XLSX/XLSM**, **PPTX**, **ODT/ODS/ODP**, **CSV/TSV**, **TXT/MD/LOG**, **JSON**,
**XML**, **HTML**. Up to 50 MB and 1,000,000 characters of text per file.

Not supported: scanned PDFs (they contain pictures, not text; there is no OCR) and the old binary `.doc`, `.xls`, `.ppt`
(save them as `.docx`, `.xlsx`, `.pptx` first). Upload works in the web app.

Upload a file, choose the languages and press **Analyze & Translate**. The whole document is processed in the background;
the result is saved to History, and Export gives you the complete translation and entity list.

## Accuracy

What we measured (full tables, method and caveats in [`evaluation/RESULTS.md`](evaluation/RESULTS.md)):

* **Translation (English to X, chrF++ on 40 WMT24++ segments per language):** Azure scores 32-66 across Hindi, French,
  German, Spanish, Russian, Chinese, Arabic and Japanese. The offline models are close to Azure for Hindi (35.2 vs 36.0)
  and within 3-8 points for French, German, Spanish and Arabic. They are clearly weaker for Russian and Chinese, and
  **offline Japanese is weak** (17.9 chrF++ against Azure's 38.3, up from 4.4 after replacing the model; some outputs are still garbled, so use Azure for Japanese).
* **Offline translation for the Indian languages (English to X, chrF++ on 40 WMT24++ segments each):** IndicTrans2 is about as good as Azure:
  better for Marathi, Gujarati, Punjabi, Tamil, Telugu and Kannada (+1 to +8), slightly worse for Hindi and Malayalam (-1 to -3) and Bengali (-4).
  It is much slower on a laptop CPU (7-34 characters per second). Odia and Assamese work but are not measured.
* **English entity recognition (strict F1):** the default is the B-noFIN student, a small model trained on news, WNUT-2017 and BTC text. Over three training runs it scores 0.762 +- 0.009 on English-EWT
  (text it was not trained on), against 0.703 for the previous default `dslim/bert-base-NER`; names only: 0.59 on WNUT-2017 and 0.79 on BTC; 0.19 on financial text, which it was not trained on.
  The figures that follow are for the previous default: about 0.56-0.61 on Wikipedia text, 0.49 on noisy social media (full WNUT-2017 test set), 0.40 on Twitter and
  0.18 on financial text. Informal and financial text are hard: on Twitter most names are missed, on financial text many get the wrong type.
  Larger candidate models score 0.02-0.19 higher but are slower.
* **Hindi entity recognition (strict F1):** 0.83 on 864 human-labelled Hindi sentences (Naamapadam) and 0.76 on 3,094 sentences of a second dataset (HiNER),
  up from 0.65 and 0.53 with the model used before. Person names are found best (about 0.8-0.9), organizations worst (about 0.64-0.73). Dates are not detected (the previous model
  did not detect them either).
* **Hindi typed in English letters (Hinglish):** recognised by a word-list check (`backend/hinglish.py`) and sent to the Hindi model, which scores 0.94 on 125 sentences written by the project team's assistant
  and reviewed by a Hindi-speaking team member (one label corrected; the old route scored 0.71). Translation uses Azure's `hi-Latn` source for such text (the offline model and MyMemory cannot read it). Names typed without capital letters are found less well (0.76 on 10 such sentences),
  and a short message with a single Hindi word is not recognised.
* **Other Indian languages (offered in the app, marked "beta"):** the same open (CC0) model, trained only on Hindi, finds names in Marathi (F1 0.83), Telugu (0.85), Malayalam (0.85),
  Gujarati (0.83), Kannada (0.83), Bengali (0.81), Tamil (0.75) and Punjabi (0.73) on human-labelled news-style test sentences. Odia (0.27) does not work and Assamese (0.50 on only 51 sentences) is uncertain.
  These tests come from the same data family as the model's training data, and for Hindi the score fell from 0.83 to 0.76 and 0.60 on independent sets, so treat the numbers as optimistic. The language buttons carry a quality badge and a note; the labels come from `backend/language_status.json` (`GET /api/languages`).
  Offline translation (IndicTrans2) covers these languages and Odia and Assamese too (see "Translation providers"); language detection recognises all of them
  by their script (Odia 99.9%, Assamese 92%, the others 96-100% on test sentences).
* **Other languages (strict F1 with the default `Davlan/xlm-roberta-base-ner-hrl`, human-labelled test sets, ordinary cased text):** German 0.82, Arabic 0.81 (its training data may include part of that test set), Chinese 0.71-0.78,
  Russian 0.74, Japanese 0.64-0.72, against 0.35-0.51 for the model used before. On the hard benchmark with all text lower-cased, short and without punctuation it scores German 0.44, Spanish 0.36, French 0.46, Chinese 0.53;
  organisations are the weakest type everywhere. Spanish and French cased text was measured only on automatically labelled WikiANN data, where the model used before scores higher (0.85 against 0.56-0.61) because it was trained on that data, so that comparison says little. Chinese and Japanese entity highlighting used to cover whole clauses and was fixed.

Accuracy depends on the language, domain and quality of the source text. Spot-check anything that matters.

## Project layout

```
backend/      FastAPI app, text extraction, offline translation, Azure and LLM clients, tests
frontend/     Expo / React Native (web) app
evaluation/   benchmark scripts and recorded results
```

Architecture, API reference and design decisions: [`project_documentation.md`](project_documentation.md).

## Development

```bash
cd backend  && pip install -r requirements-dev.txt && python -m pytest     # ~1 minute, no network or model downloads
cd frontend && npx tsc --noEmit
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow, how to add a language or a translation provider, and how to measure
an accuracy change before proposing it.

## Known limitations

* Offline translation for Indian languages is slow on a CPU (roughly 3,500 characters a minute), so very long documents take a
  long time; use Azure for those. Hindi typed in English letters (Hinglish) is translated by Azure only.
* Windows: if loading a translation model fails with `operator torchvision::nms does not exist`, the installed `torchvision`
  package is broken or blocked (Smart App Control reports `WinError 4551` for its `_C.pyd`). The project does not use
  `torchvision`: `pip uninstall torchvision` fixes it.
* Machine translation can still translate names (for example the word "Gravity" in a heading) or word things literally.
* Entity recognition makes mistakes, especially on technical terms and names it has not seen (see the accuracy numbers).
* The server is for a single machine: uploads are kept on local disk (`DOC_DIR`). Document jobs are saved in the SQL database, so a
  restart does not lose them: finished jobs stay readable and an interrupted job is restarted once automatically.
* `npm audit` reports findings in the frontend dependency tree. They are in Expo's development tooling (not part of what
  the browser runs) and in `xlsx`, which is used only to *write* spreadsheets, never to read untrusted files.
* The model for languages other than English and the Indian languages (`Davlan/xlm-roberta-base-ner-hrl`) is trained on ten languages and is weaker on text typed without capital letters
  (Spanish 0.36, German 0.44, French 0.46 on our lower-case test); an alternative that does better there (Otter, below) is registered but not used for any language yet.

## License

[MIT](LICENSE). Third-party models, data and code keep their own licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Acknowledgements

IndicTrans2 and IndicTransToolkit (AI4Bharat, Varun Gumma), the rotary IndicTrans2 models (Gumma, Chitale, Bali),
Helsinki-NLP OPUS-MT, `dslim/bert-base-NER`, B-noFIN (distilroberta-base), `neuronsbyisshu/indicbert-hi-ner-naamapadam`, `Davlan/xlm-roberta-base-ner-hrl`, Hugging Face Transformers, FastAPI,
Expo / React Native, and the benchmark authors listed in `THIRD_PARTY_NOTICES.md`.
