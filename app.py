import ssl
import urllib3
from urllib3.exceptions import InsecureRequestWarning
import certifi
import time

# Disable SSL warnings and verification for development
urllib3.disable_warnings(InsecureRequestWarning)

# Create SSL context that doesn't verify certificates
ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE

# Force Python to use unverified context
ssl._create_default_https_context = ssl._create_unverified_context

from flask import Flask, render_template, request, send_from_directory, send_file, jsonify
import markdown
import os
import sys
import json
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from pathlib import Path
from google import genai
from google.genai import types
import httpx  # used to create a custom client for SSL bypass
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from datetime import datetime

# Additional SSL/HTTPS handling
os.environ['PYTHONHTTPSVERIFY'] = '0'
os.environ['REQUESTS_CA_BUNDLE'] = ''
os.environ['CURL_CA_BUNDLE'] = ''

# enforce UTF-8 for stdout/stderr so that emoji or other
# non‑BMP characters won't crash on machines with a
# non‑UTF8 locale (common on Windows).
# This makes the app portable across PCs.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")
# also set the PYTHONUTF8 environment flag for subprocesses
os.environ.setdefault("PYTHONUTF8", "1")

app = Flask(__name__)

limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["5 per minute"]
)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
CHAT_HISTORY_FILE = os.path.join(BASE_DIR, "chat_history.json")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'}
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

load_dotenv(os.path.join(BASE_DIR, ".env"))

api_key = os.getenv("AI_API_KEY")
if api_key:
    os.environ["GEMINI_API_KEY"] = api_key

# Initialize Google API client with SSL bypass options
# we create an httpx client with verify=False so that self-signed certificates
# or other chain issues won't raise errors during requests. The httpx client
# is then handed to the genai client via http_options.
try:
    insecure_http = httpx.Client(verify=False)
    http_opts = types.HttpOptions(httpxClient=insecure_http)
    client = genai.Client(api_key=api_key, http_options=http_opts)
except Exception as e:
    print(f"Warning: Could not initialize genai client: {e}")
    # fallback to default initialization, which may still suffer SSL issues
    client = genai.Client()


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def get_mime_type(filename):
    ext = filename.rsplit('.', 1)[1].lower()
    mime_types = {
        'jpg': 'image/jpeg',
        'jpeg': 'image/jpeg',
        'png': 'image/png',
        'gif': 'image/gif',
        'webp': 'image/webp',
        'bmp': 'image/bmp'
    }
    return mime_types.get(ext, 'image/jpeg')


def save_chat_message(filename, user_msg, ai_msg):
    """Sohbet mesajını geçmişe kaydet"""
    try:
        history = []
        if os.path.exists(CHAT_HISTORY_FILE):
            with open(CHAT_HISTORY_FILE, 'r', encoding='utf-8') as f:
                history = json.load(f)
        
        history.append({
            "timestamp": datetime.now().isoformat(),
            "image": filename,
            "user": user_msg,
            "ai": ai_msg
        })
        
        with open(CHAT_HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Sohbet geçmişi kaydetme hatası: {e}")


def get_chat_history():
    """Tüm sohbet geçmişini al"""
    try:
        if os.path.exists(CHAT_HISTORY_FILE):
            with open(CHAT_HISTORY_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return []
    except Exception as e:
        print(f"Sohbet geçmişi okuma hatası: {e}")
        return []


@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)


def get_recipe_from_ai(image_path, user_message):
    """Google Generative AI SDK kullanarak tarif önerisi al"""
    if not api_key:
        return "❌ Hata: AI_API_KEY ortam değişkeni ayarlanmamış!"
    
    try:
        if not os.path.exists(image_path):
            return "❌ Hata: Fotoğraf bulunamadı!"
        
        with open(image_path, "rb") as f:
            image_bytes = f.read()
        
        if not image_bytes:
            return "❌ Hata: Fotoğraf boş veya okunamadı!"
        
        mime_type = get_mime_type(image_path)
        
        thanks_keywords = ['teşekkür', 'sağol', 'sağ ol', 'thanks', 'thx', 'eyvallah', 'tşk', 'çok güzel', 'çok iyi', 'harika', 'mükemmel', 'ellerine sağlık']
        is_thanks = any(keyword in user_message.lower() for keyword in thanks_keywords)
        
        if is_thanks:
            response_text = "🙏 Çok memnun oldum yardımcı olabildim için! Eğer başka bir fotoğraf yüklemek veya tarif hakkında daha fazla soru sormak istersen, ben buradayım. Afiyet olsun! 😊"
            return response_text
        
        is_default_message = user_message == "Bu malzemeleri ne yapabilirim?" or user_message.strip() == ""
        
        if is_default_message:
            prompt = (
                "Fotoğraftaki tüm malzemeleri ÇOK DETAYLI analiz et.\n"
                "Bu malzemeleri kullanarak EN İYİ ve EN LEZZET Türk yemeği tarifini oluştur.\n\n"
                "ÖNEMLİ FORMAT KURALLARI:\n"
                "- Başlıkları **kalın** yap (örneğin **Malzemeler**)\n"
                "- Malzemeleri - ile listele (örneğin -malzeme 1 miktarıyla)\n"
                "- Adımları 1., 2., 3. ile DETAYLI numarala\n"
                "- Her adımı tam ve anlaşılır yaz\n"
                "- ASLA yanıtı kesme, tümünü tamamla\n"
                "- Çok detaylı ve yardımcı ol\n\n"
                "TARİF FORMATI:\n\n"
                "**TARİF ADI**\n"
                "[Çok açıklayıcı tarif adı]\n\n"
                "**MALZEMELER**\n"
                "- [malzeme 1 - miktarıyla]\n"
                "- [malzeme 2 - miktarıyla]\n"
                "- [malzeme 3 - miktarıyla]\n"
                "[Tüm malzemeleri fotoğraftan çıkar]\n\n"
                "**YAPILIŞI**\n"
                "1. [Çok detaylı ilk adım - ne yapacağını açıkla]\n"
                "2. [İkinci adım - devamı]\n"
                "3. [Üçüncü adım - detaylı]\n"
                "[En az 8-10 adım kadar detaylı yap]\n\n"
                "**PİŞİRME SÜRESİ**\n"
                "[Toplam süre + hazırlık süresi]\n\n"
                "**KALORİ**\n"
                "[Porsiyon başına yaklaşık kalori]\n\n"
                "**ORTALAMA MALİYET (TARİF İÇİN)**\n"
                "[Malzemelerin ortalama TL cinsinden toplam maliyeti - güncel market fiyatlarına göre gerçekçi tahmin yap]\n\n"
                "**İPUÇLARI**\n"
                "[Çok detaylı sağlıklı öneriler, varyasyonlar, servis önerileri]\n\n"
                "**SERVİS ÖNERİSİ**\n"
                "[Nasıl servis edileceği, yanında ne yenileceği]\n\n"
                "---\n\n"
                "**ALIŞ VERİŞ LİSTESİ - EKSİK MALZEMELER**\n\n"
                "ÖNCELİKLE:\n"
                "- Fotoğraftaki MEVCUT malzemeleri listele\n"
                "- Bu tarifi yapmak için EKSİK olan malzemeleri belirle\n"
                "- Eksik her malzemenin YANINDA Türkiye'deki ortalama MARKET FİYATINI (2024-2025 güncel fiyat) yazılı olarak ver\n\n"
                "FORMAT:\n"
                "**Fotoğrafta Mevcut Malzemeler:**\n"
                "- [malzeme 1]\n"
                "- [malzeme 2]\n"
                "[Tümünü listele]\n\n"
                "**Bu Tarif İçin Eksik Malzemeler ve Fiyatları:**\n"
                "- [Eksik malzeme 1] - Ortalama: [FİYAT] TL\n"
                "- [Eksik malzeme 2] - Ortalama: [FİYAT] TL\n"
                "[Tüm eksikleri detaylı fiyatlarıyla listele]\n\n"
                "**Alışveriş Listesinin Toplam Maliyeti:** [TOPLAM] TL\n\n"
                "NOT: Fiyatları realistik, güncel ve Türkiye ortalamasına uygun yaz. Büyük market zincirlerine göre fiyatlandır.\n\n"
                "---\n\n"
                "Türkçe, ÇOK DETAYLI, uygulanabilir ve profesyonel olarak cevap ver! Tüm bölümleri doldur!"
            )
        else:
            prompt = (
                f"Kullanıcı şunu soruyor: {user_message}\n\n"
                "Fotoğraftaki malzemeleri analiz et ve sorulara ÇOK DETAYLI yardımcı bir şekilde cevap ver.\n\n"
                "FORMAT KURALLARI:\n"
                "- Gerektiğinde **kalın** başlıklar kullan\n"
                "- Listeler için - veya 1., 2. kullan\n"
                "- ASLA yanıtı kesme, tümünü tamamla\n"
                "- Çok detaylı ve samimi cevap ver\n"
                "- Her cümleyi tam bitir\n\n"
                "Eğer tarif soruyorsa, tam ve uygulanabilir tarif ver. Eğer sohbet ise, yardımcı ve eğlenceli ol!\n\n"
                "Türkçe ve çok detaylı olarak yardımcı ol!"
            )
        
        try:
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=[
                    prompt,
                    types.Part(
                        inline_data=types.Blob(
                            mime_type=mime_type,
                            data=image_bytes
                        )
                    )
                ],
                config=types.GenerateContentConfig(
                    max_output_tokens=16384,
                    temperature=0.7
                )
            )
        except Exception as api_error:
            error_msg = str(api_error)
            # Check for 503 Service Unavailable and retry
            if "503" in error_msg or "UNAVAILABLE" in error_msg:
                print("⏳ API aşırı yük durumundadır. 3 saniye içinde yeniden deneniyor...")
                time.sleep(3)
                try:
                    response = client.models.generate_content(
                        model='gemini-2.5-flash',
                        contents=[
                            prompt,
                            types.Part(
                                inline_data=types.Blob(
                                    mime_type=mime_type,
                                    data=image_bytes
                                )
                            )
                        ],
                        config=types.GenerateContentConfig(
                            max_output_tokens=16384,
                            temperature=0.7
                        )
                    )
                except Exception as retry_error:
                    return "⏳ API şu anda çok meşgul. Lütfen birkaç dakika sonra tekrar deneyin. (Hata: Servis geçici olarak kullanılamıyor)"
            elif "SSL" in error_msg or "certificate" in error_msg.lower():
                # Retry with SSL bypass
                import urllib3
                urllib3.disable_warnings()
                try:
                    response = client.models.generate_content(
                        model='gemini-2.5-flash',
                        contents=[
                            prompt,
                            types.Part(
                                inline_data=types.Blob(
                                    mime_type=mime_type,
                                    data=image_bytes
                                )
                            )
                        ],
                        config=types.GenerateContentConfig(
                            max_output_tokens=8192,
                            temperature=0.7
                        )
                    )
                except Exception as ssl_retry_error:
                    raise ssl_retry_error
            else:
                raise api_error
        
        if response.text:
            return response.text
        else:
            return "❌ AI yanıt veremedi. Fotoğrafı kontrol et ve tekrar dene."
            
    except FileNotFoundError:
        return "❌ Hata: Fotoğraf dosyası bulunamadı!"
    except ValueError as e:
        return f"❌ API Hatası: Fotoğraf formatı geçersiz. {str(e)}"
    except Exception as e:
        error_msg = str(e)
        if "401" in error_msg or "unauthorized" in error_msg.lower():
            return "❌ API Hatası: API Key geçersiz veya yetki yok. .env dosyasını kontrol et."
        elif "429" in error_msg or "too many requests" in error_msg.lower():
            return "❌ API Hatası: Çok fazla istek gönderildi. Lütfen 1 dakika bekleyip tekrar deneyin."
        elif "503" in error_msg or "UNAVAILABLE" in error_msg:
            return "⏳ API şu anda bakım/aşırı yük durumundadır. Lütfen birkaç dakika sonra tekrar deneyin."
        else:
            return f"❌ Bir hata oluştu: {error_msg[:100]}"


@app.route("/", methods=["GET", "POST"])
def index():
    files = []
    try:
        files = [f for f in os.listdir(app.config["UPLOAD_FOLDER"]) 
                 if allowed_file(f) and os.path.isfile(os.path.join(app.config["UPLOAD_FOLDER"], f))]
        files.sort(key=lambda x: os.path.getmtime(os.path.join(app.config["UPLOAD_FOLDER"], x)), reverse=True)
    except:
        files = []

    if request.method == "POST":
        files = request.files.getlist("photo")
        user_text = request.form.get("message", "Bu malzemelerle ne yapabilirim?")

        if not files or not any(f.filename for f in files):
            return render_template("index.html", error="❌ Lütfen en az bir fotoğraf seçin!", files=files)
        
        valid_files = [f for f in files if f and allowed_file(f.filename)]
        if not valid_files:
            return render_template("index.html", error="❌ Sadece PNG, JPG, GIF, WebP ve BMP dosyaları desteklenmektedir!", files=files)

        saved_files = []
        for file in valid_files[:5]:
            filename = secure_filename(file.filename)
            if filename:
                save_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
                try:
                    file.save(save_path)
                    saved_files.append(filename)
                except Exception as e:
                    print(f"Dosya kaydetme hatası {filename}: {e}")
        
        if not saved_files:
            return render_template("index.html", error="❌ Dosya kaydedilemedi!", files=files)
        
        filename = saved_files[0]
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        
        try:
            ai_response = get_recipe_from_ai(save_path, user_text)

            # convert markdown to clean HTML on server
            try:
                html_content = markdown.markdown(ai_response)
                # remove blockquotes - they look weird
                html_content = html_content.replace('<blockquote>', '<div style="margin-left:8px; padding-left:8px; border-left:3px solid #ccc;">')
                html_content = html_content.replace('</blockquote>', '</div>')
            except Exception as e:
                print(f"Markdown conversion error: {e}")
                html_content = ai_response

            # save this interaction to chat history so it appears on /history
            try:
                save_chat_message(filename, user_text, ai_response)
            except Exception as e:
                # don't block the response if history saving fails
                print(f"Geçmiş kaydedilemedi: {e}")

            uploaded_info = filename
            if len(saved_files) > 1:
                uploaded_info += f" (+{len(saved_files)-1} fotoğraf daha)"
            now = datetime.now().strftime("%H:%M | %d.%m.%Y")
            return render_template(
                "index.html", 
                result=html_content, 
                image_url=f"/uploads/{filename}",
                uploaded_image=uploaded_info,
                files=files,
                current_time=now
            )
        except Exception as e:
            return render_template("index.html", error=f"❌ Dosya yükleme hatası: {str(e)}", files=files)
    
    # same adjustment for the GET case
    now = datetime.now().strftime("%H:%M | %d.%m.%Y")
    return render_template("index.html", files=files, current_time=now, content="")


@app.route("/api/ask", methods=["POST"])
@limiter.limit("3 per minute")
def ask_ai():
    """Yüklenen fotoğraf hakkında AI'ya soru sor"""
    data = request.json
    filename = data.get("filename")
    message = data.get("message", "Bu malzemelerle ne yapabilirim?")

    # handle special case when user just says thanks or similar without an image
    thanks_keywords = ['teşekkür', 'sağol', 'sağ ol', 'thanks', 'thx', 'eyvallah', 'tşk', 'çok güzel', 'çok iyi', 'harika', 'mükemmel', 'ellerine sağlık']
    if not filename:
        if any(keyword in message.lower() for keyword in thanks_keywords):
            # reply with a friendly message directly
            resp_text = "🙏 Çok memnun oldum yardımcı olabildim için! Her zaman beklerim."
            save_chat_message('', message, resp_text)
            return jsonify({"response": resp_text})
        else:
            return jsonify({"error": "Filename gerekli!"}), 400

    image_path = os.path.join(app.config["UPLOAD_FOLDER"], secure_filename(filename))
    
    if not os.path.exists(image_path):
        return jsonify({"error": "Fotoğraf bulunamadı!"}), 404
    
    response = get_recipe_from_ai(image_path, message)
    
    save_chat_message(filename, message, response)
    
    return jsonify({"response": response})


@app.route("/api/history", methods=["GET"])
def get_history():
    """Sohbet geçmişini al"""
    history = get_chat_history()
    return jsonify({"history": history})


@app.route("/history")
def history():
    """Sohbet geçmişi sayfası"""
    chat_history = get_chat_history()
    # convert markdown to HTML for cleaner display
    try:
        for chat in chat_history:
            if 'ai' in chat:
                html_ai = markdown.markdown(chat['ai'])
                html_ai = html_ai.replace('<blockquote>', '<div style="margin-left:8px; padding-left:8px; border-left:3px solid #ccc;">')
                html_ai = html_ai.replace('</blockquote>', '</div>')
                chat['ai'] = html_ai
    except Exception as e:
        print(f"History markdown conversion error: {e}")
    return render_template("history.html", history=chat_history)


@app.route("/history.json")
def history_json():
    """JSON formatında geçmiş dosyasını indirt"""
    try:
        if os.path.exists(CHAT_HISTORY_FILE):
            return send_file(CHAT_HISTORY_FILE, as_attachment=True)
        else:
            return "[]", 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/profile")
def profile():
    """Basit kullanıcı profili sayfası"""
    return render_template("profile.html")


@app.route("/clear_history", methods=["POST"])
def clear_history():
    """Sohbet geçmişini temizle"""
    try:
        with open(CHAT_HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f, ensure_ascii=False, indent=2)
        return jsonify({"success": True, "message": "Sohbet geçmişi temizlendi"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/weekly-plan")
def weekly_plan():
    """Haftalık yemek planı sayfası"""
    current_time = datetime.now().strftime("%H:%M - %d/%m/%Y")
    return render_template("weekly_plan.html", current_time=current_time)


@app.route("/get-recipe", methods=["POST"])
def get_recipe():
    """Verilen yemeğin tarifini AI'dan çek"""
    try:
        data = request.json
        dish_name = data.get("dish_name", "")
        
        if not dish_name:
            return jsonify({"error": "Yemek adı boş"}), 400
        
        prompt = (
            f"'{dish_name}' yemeğinin tamamen Türkçe, çok detaylı, adım adım tarifini ver.\n\n"
            "FORMAT KURALLARI:\n"
            "- Başlık: ## {yemek_adı}\n"
            "- Malzemeler başlığı ve detaylı liste\n"
            "- Hazırlama başlığı ve adım adım talimatlar\n"
            "- Pişirme süresi, kişi sayısı bilgisi\n"
            "- Lezzetli ipuçları ve öneriler\n"
            "- Çok detaylı ve uygulanabilir yaz\n\n"
            "Lütfen başlığa emoji ekle (örn: 🍲 Mercimek Çorbası)\n"
            "Tarifi tam ve açık bir şekilde ver."
        )
        
        try:
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=[prompt],
                config=types.GenerateContentConfig(
                    max_output_tokens=8192,
                    temperature=0.7
                )
            )
            
            recipe_text = response.text if response.text else "Tarif oluşturulamadı."
            return jsonify({"recipe": recipe_text})
            
        except Exception as ssl_error:
            if "SSL" in str(ssl_error) or "certificate" in str(ssl_error).lower():
                import urllib3
                urllib3.disable_warnings()
                response = client.models.generate_content(
                    model='gemini-2.5-flash',
                    contents=[prompt],
                    config=types.GenerateContentConfig(
                        max_output_tokens=8192,
                        temperature=0.7
                    )
                )
                recipe_text = response.text if response.text else "Tarif oluşturulamadı."
                return jsonify({"recipe": recipe_text})
            else:
                raise ssl_error
                
    except Exception as e:
        return jsonify({"error": f"Hata: {str(e)}"}), 500


if __name__ == "__main__":
    app.run(debug=True)
