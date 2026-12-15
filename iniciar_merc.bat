@echo off
chcp 65001 >nul
title Plataforma MERC V1.1 - Servidor Unificado (RADAR + ESCUDO + BRUJULA + DELTA + RSH2)

echo ============================================================
echo   Plataforma MERC V1.1 - Sala de Situacion SIG (4 Fases Completas)
echo   Base de Datos: localhost:5433/merc (EPSG:32616)
echo   URL Local:     http://127.0.0.1:8000/
echo ============================================================
echo.

if not exist "%~dp0frontend\dist\index.html" (
    echo [1/2] No se encontro frontend\dist\index.html. Compilando SPA...
    cd /d "%~dp0frontend"
    call npm run build
    if errorlevel 1 (
        echo [ERROR] Fallo la compilacion del frontend.
        pause
        exit /b 1
    )
) else (
    echo [1/2] Frontend compilado detectado en frontend\dist\index.html.
)

cd /d "%~dp0backend"
echo [2/2] Levantando servidor FastAPI + SPA en http://127.0.0.1:8000/ ...
echo       Presiona CTRL+C en esta ventana para detener el servidor.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000/"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

if errorlevel 1 (
    echo.
    echo [ERROR] El servidor termino con errores. Verifica PostgreSQL en localhost:5433/merc.
    pause
)
