# GenaGrammar Bot — Deployment Guide

## Files in this folder
- bot.py                           — main bot
- grammar_non_if_conditionals.json — 30 questions, Category 1
- grammar_concessive_inversion.json — 15 questions, Category 2
- grammar_cause_effect.json        — 25 questions, Category 3
- requirements.txt
- .env.template                    — copy to .env and fill in values
- gena-grammar.service             — systemd service file

---

## 1. Create GitHub repo (on your PC)

Create a new repo, e.g. johnaaiton-art/gena-grammar-bot
Push all files EXCEPT .env and google-creds.json (add both to .gitignore)

---

## 2. Clone onto VM

```bash
ssh -i C:\Users\John\.ssh\id_rsa yc-user@178.154.198.14
cd ~
git clone https://github.com/johnaaiton-art/gena-grammar-bot.git gena-grammar
cd ~/gena-grammar
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

---

## 3. Upload secrets (from PC PowerShell)

```powershell
# Upload google-creds.json
scp -i C:\Users\John\.ssh\id_rsa "C:\Users\John\YandexDisk\Python\innovative vocab\AI magic\yandex\google-creds.json" yc-user@178.154.198.14:~/gena-grammar/google-creds.json

# Upload .env (create it first from .env.template with real values)
scp -i C:\Users\John\.ssh\id_rsa "C:\path\to\.env" yc-user@178.154.198.14:~/gena-grammar/.env
```

Or create .env directly on VM:
```bash
cat > .env << 'EOF'
TELEGRAM_TOKEN=xxx
DEEPSEEK_API_KEY=xxx
SHEET_ID=xxx
GOOGLE_APPLICATION_CREDENTIALS=google-creds.json
EOF
```

---

## 4. Install systemd service

```bash
sudo cp ~/gena-grammar/gena-grammar.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable gena-grammar.service
sudo systemctl start gena-grammar.service
sudo systemctl status gena-grammar.service
```

---

## 5. Normal update workflow (after changes on PC)

On PC:
```powershell
cd path\to\gena-grammar-bot
git add .
git commit -m "update"
git push origin main
```

On VM:
```bash
cd ~/gena-grammar
git pull origin main
sudo systemctl restart gena-grammar.service
sudo systemctl status gena-grammar.service
```

---

## 6. View logs

```bash
sudo journalctl -u gena-grammar.service -f
sudo journalctl -u gena-grammar.service -n 50
```

---

## Google Sheets
- The bot auto-creates a tab called "Gena Grammar Progress" in your Sheet
- Columns: date, user_id, category, question_id, correct_answer, student_answer, correct
- Same Sheet ID and service account as HablaRápido works fine

---

## Bot commands
- /start  — main menu (choose category)
- /menu   — same as /start
- /help   — same as /start
