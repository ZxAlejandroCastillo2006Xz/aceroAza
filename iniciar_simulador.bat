@echo off
title Simulador Aceros AZA
rem El token NO se guarda en este archivo: es una credencial del dispositivo (se crea con crear_demo o crear_token_dispositivo).
if "%API_TOKEN_SIMULADOR%"=="" set /p API_TOKEN_SIMULADOR=Token del dispositivo: 
if "%AZA_LOTES%"=="" set /p AZA_LOTES=Codigos de lote separados por coma (los imprime crear_demo): 
if "%AZA_URL%"=="" set AZA_URL=https://aceroaza.onrender.com
python simulador/simulador_final.py --url %AZA_URL% --intervalo 4
pause
