"""
GenaGrammar - Advanced English Grammar Practice Bot
Student: Gena (advanced level)

Three grammar categories, each with fill-the-blank + AI feedback + speaking practice:
  1. Non-if conditionals  (grammar_non_if_conditionals.json)   - 30 items, 10 per type
  2. Concessive inversion (grammar_concessive_inversion.json)  - 15 items
  3. Cause & effect verbs (grammar_cause_effect.json)          - 25 items, 5 per verb

Flow per question:
  - Show normal sentence + blank prompt
  - Gena types his answer
  - AI checks and gives feedback
  - Speaking question shown
  - Gena replies by text or voice
  - AI gives spoken response feedback
  - Next question
"""

import os
import re
import json
import logging
import asyncio
import random
from datetime import datetime
from dotenv import load_dotenv

import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, filters, ContextTypes
)
import gspread
from google.oauth2.service_account import Credentials
from google.cloud import texttospeech, speech

load_dotenv()
logging.basicConfig(
    format='%(asctime)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ─── CONFIG ──────────────────────────────────────────────────────────────────

TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_URL     = "https://api.deepseek.com/v1/chat/completions"
GOOGLE_CREDS     = "google-creds.json"
SHEET_ID         = os.getenv("SHEET_ID")

TAB_GRAMMAR = "Gena Grammar Progress"

GRAMMAR_FILES = {
    "1": {
        "file":  "grammar_non_if_conditionals.json",
        "label": "Non-if conditionals  (Should / Were to / Had)",
        "emoji": "🔀"
    },
    "2": {
        "file":  "grammar_concessive_inversion.json",
        "label": "Concessive inversion  (Good though he is...)",
        "emoji": "↩️"
    },
    "3": {
        "file":  "grammar_cause_effect.json",
        "label": "Cause & effect verbs  (stem from / foster / trigger...)",
        "emoji": "🔗"
    },
}

# ─── SESSION STORE ────────────────────────────────────────────────────────────

sessions: dict = {}

def get_session(user_id: int) -> dict:
    if user_id not in sessions:
        sessions[user_id] = {
            "mode": None,
            "category": None,
            "questions": [],
            "index": 0,
            "current_q": None,
            "awaiting_grammar_answer": False,
            "awaiting_speaking_answer": False,
        }
    return sessions[user_id]

# ─── LOAD GRAMMAR DATA ────────────────────────────────────────────────────────

def load_grammar_file(pack_key: str) -> list:
    info = GRAMMAR_FILES.get(pack_key)
    if not info:
        return []
    path = info["file"]
    if not os.path.exists(path):
        logger.error(f"Grammar file not found: {path}")
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    logger.info(f"Loaded {len(data)} items from {path}")
    return data

# ─── GOOGLE SHEETS ────────────────────────────────────────────────────────────

def get_sheet_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds  = Credentials.from_service_account_file(GOOGLE_CREDS, scopes=scopes)
    return gspread.authorize(creds)

def get_or_create_tab(sheet, tab_name: str, headers: list):
    try:
        ws = sheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = sheet.add_worksheet(title=tab_name, rows=2000, cols=len(headers))
        ws.append_row(headers)
    return ws

def save_grammar_result(user_id: int, q: dict, student_answer: str, correct: bool, category: str):
    try:
        client = get_sheet_client()
        sheet  = client.open_by_key(SHEET_ID)
        ws     = get_or_create_tab(
            sheet, TAB_GRAMMAR,
            ["date", "user_id", "category", "question_id",
             "correct_answer", "student_answer", "correct"]
        )
        ws.append_row([
            datetime.now().strftime("%Y-%m-%d %H:%M"),
            str(user_id),
            category,
            q.get("id", ""),
            q.get("answer", ""),
            student_answer,
            "✅" if correct else "❌",
        ])
    except Exception as e:
        logger.error(f"Failed to save grammar result: {e}")

# ─── DEEPSEEK ─────────────────────────────────────────────────────────────────

async def deepseek(prompt: str, system: str = "You are a professional English language tutor for advanced learners.") -> str:
    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": 300,
        "temperature": 0.7,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(DEEPSEEK_URL, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                data = await resp.json()
                return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        logger.error(f"DeepSeek error: {e}")
        return "Sorry, I couldn't generate a response right now."

# ─── GOOGLE TTS ───────────────────────────────────────────────────────────────

async def make_tts(text: str) -> str | None:
    """Returns path to OGG audio file, or None on failure."""
    try:
        client = texttospeech.TextToSpeechClient()
        synthesis_input = texttospeech.SynthesisInput(text=text)
        voice = texttospeech.VoiceSelectionParams(
            language_code="en-US",
            name="en-US-Chirp3-HD-Aoede",
        )
        audio_config = texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.OGG_OPUS
        )
        response = client.synthesize_speech(
            input=synthesis_input, voice=voice, audio_config=audio_config
        )
        path = f"tts_{random.randint(10000,99999)}.ogg"
        with open(path, "wb") as f:
            f.write(response.audio_content)
        return path
    except Exception as e:
        logger.error(f"TTS error: {e}")
        return None

# ─── GOOGLE STT ───────────────────────────────────────────────────────────────

async def transcribe_voice(ogg_path: str) -> str:
    try:
        client = speech.SpeechClient()
        with open(ogg_path, "rb") as f:
            audio_content = f.read()
        audio  = speech.RecognitionAudio(content=audio_content)
        config = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.OGG_OPUS,
            sample_rate_hertz=48000,
            language_code="en-US",
        )
        response = client.recognize(config=config, audio=audio)
        texts = [r.alternatives[0].transcript for r in response.results if r.alternatives]
        return " ".join(texts).strip()
    except Exception as e:
        logger.error(f"STT error: {e}")
        return ""

# ─── MENUS ────────────────────────────────────────────────────────────────────

async def send_main_menu(chat_id: int, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 *Welcome, Gena!*\n\n"
        "Choose a grammar category to practise:\n\n"
        "🔀 *1 — Non-if conditionals*\n"
        "   _Should he come / Were I to / Had I known_\n\n"
        "↩️ *2 — Concessive inversion*\n"
        "   _Good though he is..._\n\n"
        "🔗 *3 — Cause & effect verbs*\n"
        "   _stem from / foster / trigger / due to / result from_"
    )
    kb = [
        [InlineKeyboardButton("🔀 Non-if conditionals",   callback_data="cat_1")],
        [InlineKeyboardButton("↩️ Concessive inversion",  callback_data="cat_2")],
        [InlineKeyboardButton("🔗 Cause & effect verbs",  callback_data="cat_3")],
    ]
    await context.bot.send_message(
        chat_id=chat_id, text=text,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb)
    )

# ─── START A CATEGORY SESSION ─────────────────────────────────────────────────

async def start_category(chat_id: int, context: ContextTypes.DEFAULT_TYPE,
                         s: dict, user_id: int, cat_key: str):
    questions = load_grammar_file(cat_key)
    if not questions:
        await context.bot.send_message(chat_id=chat_id, text="⚠️ Grammar file not found. Please check the server.")
        return

    random.shuffle(questions)
    info = GRAMMAR_FILES[cat_key]

    s["category"]  = cat_key
    s["questions"] = questions
    s["index"]     = 0
    s["current_q"] = None
    s["awaiting_grammar_answer"]  = False
    s["awaiting_speaking_answer"] = False

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"{info['emoji']} *{info['label']}*\n\n"
            f"You have *{len(questions)}* questions, delivered in random order.\n"
            f"Type your answer for each blank, then answer the speaking question.\n\n"
            f"Let's go! 🚀"
        ),
        parse_mode="Markdown"
    )
    await send_grammar_question(chat_id, context, s)

# ─── SEND A GRAMMAR QUESTION ──────────────────────────────────────────────────

async def send_grammar_question(chat_id: int, context: ContextTypes.DEFAULT_TYPE, s: dict):
    idx = s["index"]
    questions = s["questions"]

    if idx >= len(questions):
        await context.bot.send_message(
            chat_id=chat_id,
            text="🎉 *Well done, Gena! You've completed all questions in this category.*",
            parse_mode="Markdown"
        )
        kb = [[InlineKeyboardButton("🔙 Back to menu", callback_data="main_menu")]]
        await context.bot.send_message(
            chat_id=chat_id,
            text="Choose another category or practise again:",
            reply_markup=InlineKeyboardMarkup(kb)
        )
        return

    q = questions[idx]
    s["current_q"] = q
    s["awaiting_grammar_answer"]  = True
    s["awaiting_speaking_answer"] = False

    cat = s["category"]
    progress = f"Question {idx + 1} of {len(questions)}"

    # Build the prompt text based on category
    if cat == "1":
        # Non-if conditionals: show normal if-sentence, then blank
        text = (
            f"📝 *{progress}*\n\n"
            f"*Normal form:*\n_{q['normal_if']}_\n\n"
            f"*Now complete the inverted form:*\n"
            f"`{q['blank_start']} {q['remainder']}`\n\n"
            f"👉 Type the missing part to fill the blank:"
        )
    elif cat == "2":
        # Concessive inversion: show although sentence, then blank
        text = (
            f"📝 *{progress}*\n\n"
            f"*Normal form:*\n_{q['normal_although']}_\n\n"
            f"*Now rewrite using inversion:*\n"
            f"`{q['blank_start']} {q['remainder']}`\n\n"
            f"👉 Type the missing part to fill the blank:"
        )
    else:
        # Cause & effect: show normal sentence, then blank
        text = (
            f"📝 *{progress}*\n\n"
            f"*Normal sentence:*\n_{q['normal_sentence']}_\n\n"
            f"*Now complete with the correct verb form:*\n"
            f"`{q['blank_sentence']}`\n\n"
            f"👉 Type the missing word(s) to fill the blank:"
        )

    kb = [[InlineKeyboardButton("⏭ Skip this question", callback_data="skip_q")]]
    await context.bot.send_message(
        chat_id=chat_id, text=text,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb)
    )

# ─── CHECK GRAMMAR ANSWER ─────────────────────────────────────────────────────

async def check_grammar_answer(chat_id: int, context: ContextTypes.DEFAULT_TYPE,
                                s: dict, user_id: int, student_text: str):
    q   = s["current_q"]
    cat = s["category"]

    correct_answer = q["answer"].strip().lower()
    student_clean  = student_text.strip().lower()

    # Flexible matching: remove punctuation for comparison
    def normalise(t):
        return re.sub(r"[^\w\s]", "", t).strip()

    is_correct = normalise(student_clean) == normalise(correct_answer)

    # Ask DeepSeek for nuanced feedback
    if cat == "1":
        context_info = f"This is a non-if conditional inversion exercise. The correct answer is: '{q['answer']}'. The full correct sentence is: '{q['full_inverted']}'"
    elif cat == "2":
        context_info = f"This is a concessive inversion exercise. The adjective is '{q['adjective']}', link verb is '{q['link_verb']}'. Correct: '{q['answer']}'. Full sentence: '{q['full_inverted']}'. Note: flexibility is acceptable — '{q['adjective']} though he is', '{q['adjective']} though he may be', '{q['adjective']} though he may sometimes be' are all valid."
    else:
        context_info = f"This is a cause-and-effect verb exercise. The verb is '{q['verb']}', tense: {q.get('tense','')}, number: {q.get('number','')}. Correct answer: '{q['answer']}'. Full sentence: '{q['full_sentence']}'"

    feedback_prompt = (
        f"{context_info}\n\n"
        f"Student's answer: '{student_text}'\n\n"
        f"Give brief, encouraging feedback in 2-3 sentences:\n"
        f"1. Say if correct or not (✅ or ❌)\n"
        f"2. If wrong, explain what was needed and why, briefly and clearly\n"
        f"3. Show the complete correct sentence\n"
        f"Be warm but direct. Do not over-explain. Use English only."
    )

    feedback = await deepseek(feedback_prompt)
    save_grammar_result(user_id, q, student_text, is_correct, GRAMMAR_FILES[cat]["label"])

    await context.bot.send_message(
        chat_id=chat_id,
        text=feedback,
        parse_mode="Markdown"
    )

    # Now show the speaking question
    await send_speaking_question(chat_id, context, s)

# ─── SEND SPEAKING QUESTION ───────────────────────────────────────────────────

async def send_speaking_question(chat_id: int, context: ContextTypes.DEFAULT_TYPE, s: dict):
    q = s["current_q"]
    s["awaiting_grammar_answer"]  = False
    s["awaiting_speaking_answer"] = True

    speaking_q = q["speaking_question"]

    # TTS for the speaking question
    audio_path = await make_tts(speaking_q)

    text = (
        f"🎙 *Now let's practise speaking!*\n\n"
        f"_{speaking_q}_\n\n"
        f"Reply by voice 🎤 or type your answer:"
    )

    kb = [[InlineKeyboardButton("⏭ Skip speaking", callback_data="skip_speaking")]]

    if audio_path:
        with open(audio_path, "rb") as f:
            await context.bot.send_voice(
                chat_id=chat_id, voice=f,
                caption=text,
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(kb)
            )
        os.remove(audio_path)
    else:
        await context.bot.send_message(
            chat_id=chat_id, text=text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )

# ─── CHECK SPEAKING ANSWER ────────────────────────────────────────────────────

async def check_speaking_answer(chat_id: int, context: ContextTypes.DEFAULT_TYPE,
                                 s: dict, user_text: str):
    q = s["current_q"]
    speaking_q = q["speaking_question"]
    cat = s["category"]

    if cat == "1":
        grammar_focus = "non-if conditional inversions (Should / Were to / Had)"
    elif cat == "2":
        grammar_focus = "concessive inversion (adjective + though + subject + verb)"
    else:
        grammar_focus = "cause and effect verbs (stem from, foster, trigger, due to, result from)"

    feedback_prompt = (
        f"You are an expert English tutor for advanced learners.\n"
        f"The student is practising {grammar_focus}.\n\n"
        f"Speaking question: '{speaking_q}'\n"
        f"Student's answer: '{user_text}'\n\n"
        f"Give feedback in 3 sentences:\n"
        f"1. Brief positive comment on content or language\n"
        f"2. If they used the target grammar structure — praise it specifically. If not, gently suggest how they could use it in their answer.\n"
        f"3. Give a model version of their answer that naturally includes the target structure, prefixed with ✅\n\n"
        f"Be warm, direct, and concise. English only."
    )

    feedback = await deepseek(feedback_prompt)

    # Extract model answer for TTS
    model_line = None
    for line in feedback.split("\n"):
        if "✅" in line:
            model_line = line.replace("✅", "").strip()
            break

    audio_path = await make_tts(model_line or speaking_q)

    kb = [[InlineKeyboardButton("➡️ Next question", callback_data="next_q")]]

    if audio_path:
        with open(audio_path, "rb") as f:
            await context.bot.send_voice(
                chat_id=chat_id, voice=f,
                caption=f"_{user_text}_\n\n{feedback}",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(kb)
            )
        os.remove(audio_path)
    else:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"_{user_text}_\n\n{feedback}",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )

    s["awaiting_speaking_answer"] = False

# ─── ADVANCE TO NEXT QUESTION ─────────────────────────────────────────────────

async def advance_to_next(chat_id: int, context: ContextTypes.DEFAULT_TYPE, s: dict):
    s["index"] += 1
    s["awaiting_grammar_answer"]  = False
    s["awaiting_speaking_answer"] = False
    await send_grammar_question(chat_id, context, s)

# ─── COMMAND HANDLERS ─────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    s = get_session(user_id)
    s["awaiting_grammar_answer"]  = False
    s["awaiting_speaking_answer"] = False
    await send_main_menu(chat_id, context)

async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await cmd_start(update, context)

# ─── TEXT HANDLER ─────────────────────────────────────────────────────────────

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    s       = get_session(user_id)
    text    = update.message.text.strip()

    if s.get("awaiting_grammar_answer") and s.get("current_q"):
        await check_grammar_answer(chat_id, context, s, user_id, text)
    elif s.get("awaiting_speaking_answer") and s.get("current_q"):
        await check_speaking_answer(chat_id, context, s, text)
    else:
        await send_main_menu(chat_id, context)

# ─── VOICE HANDLER ────────────────────────────────────────────────────────────

async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    s       = get_session(user_id)

    if not s.get("awaiting_speaking_answer"):
        await context.bot.send_message(
            chat_id=chat_id,
            text="Please wait for the speaking question before sending a voice message. 🎤"
        )
        return

    # Download voice
    voice_file = await context.bot.get_file(update.message.voice.file_id)
    voice_path = f"voice_{user_id}_{random.randint(10000,99999)}.ogg"
    await voice_file.download_to_drive(voice_path)

    await context.bot.send_message(chat_id=chat_id, text="🎧 Transcribing...")

    user_text = await transcribe_voice(voice_path)
    os.remove(voice_path)

    if not user_text:
        await context.bot.send_message(
            chat_id=chat_id,
            text="Sorry, I couldn't understand the audio. Please try again or type your answer. 🎤"
        )
        return

    await check_speaking_answer(chat_id, context, s, user_text)

# ─── CALLBACK HANDLER ─────────────────────────────────────────────────────────

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query   = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    s       = get_session(user_id)
    data    = query.data

    if data == "main_menu":
        s["awaiting_grammar_answer"]  = False
        s["awaiting_speaking_answer"] = False
        await send_main_menu(chat_id, context)
        return

    if data.startswith("cat_"):
        cat_key = data.replace("cat_", "")
        await start_category(chat_id, context, s, user_id, cat_key)
        return

    if data == "next_q":
        await advance_to_next(chat_id, context, s)
        return

    if data == "skip_q":
        # Show correct answer then speaking question
        q = s.get("current_q")
        if q:
            cat = s["category"]
            if cat == "1":
                full = q.get("full_inverted", "")
            elif cat == "2":
                full = q.get("full_inverted", "")
            else:
                full = q.get("full_sentence", "")
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⏭ Skipped.\n\n✅ *Correct answer:* _{q['answer']}_\n\n*Full sentence:* _{full}_",
                parse_mode="Markdown"
            )
            await send_speaking_question(chat_id, context, s)
        return

    if data == "skip_speaking":
        s["awaiting_speaking_answer"] = False
        await advance_to_next(chat_id, context, s)
        return

# ─── MAIN ─────────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu",  cmd_menu))
    app.add_handler(CommandHandler("help",  cmd_start))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))

    logger.info("GenaGrammar bot starting...")
    app.run_polling(allowed_updates=["message", "callback_query"])

if __name__ == "__main__":
    main()
