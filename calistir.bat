@echo off
echo ========================================
echo Dolapta Ne Var? - AI Yemek Önerileri
echo ========================================
echo.

REM 
python --version >nul 2>&1
if errorlevel 1 (
    echo HATA: Python yüklü degil!
    echo Lutfen Python'u yukleyin: https://www.python.org
    pause
    exit /b 1
)

echo Python bulundu!
echo.

REM UTF-8 kod sayfasına geç ve Python çıktısı için encoding belirle
chcp 65001 >nul
set PYTHONIOENCODING=utf-8

REM 
if not exist venv (
    echo Sanal ortam olusturuluyor...
    python -m venv venv
    echo Sanal ortam olusturuldu!
)

REM 
echo Sanal ortam aktivasyon...
call venv\Scripts\activate.bat

REM 
echo Gerekli paketler yukleniyor 
pip install -q -r requirements.txt

if errorlevel 1 (
    echo HATA: Paketler yuklenmedi!
    pause
    exit /b 1
)

echo.
echo ========================================
echo BASARLANDI!
echo.
echo Uygulama baslatiliyor ve tarayici aciliyor...
echo.
echo Kapamak icin Ctrl+C'ye basiniz.
echo ========================================
echo.

REM Flask uygulamasını başlat
start cmd /c "call venv\Scripts\activate.bat && python app.py"

REM Kısa bir bekleme süresi
timeout /t 3 /nobreak > nul

REM Tarayıcıyı aç
start http://127.0.0.1:5000
