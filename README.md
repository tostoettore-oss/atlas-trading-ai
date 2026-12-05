# ATLAS Trading AI — Paper Trading MVP

Dashboard web locale per sperimentare una strategia automatizzata esclusivamente con denaro virtuale.

## Cosa include
- Dashboard Streamlit con patrimonio, liquidità, posizioni, P/L e storico.
- Dati di mercato scaricati tramite Yahoo Finance (`yfinance`). La disponibilità e la latenza dipendono dal provider e dallo strumento: non sono garantiti dati real-time.
- Strategia prototipo long-only basata su incrocio EMA 12/26, filtro RSI e sizing basato su ATR.
- Stop loss e take profit simulati; circuit breaker di drawdown.
- Database SQLite persistente.
- Possibilità di mettere in pausa il bot, modificare watchlist e limiti massimi, chiudere posizioni o fare operazioni manuali nel simulatore.

## Requisiti
- Python 3.10 o successivo
- Connessione Internet per scaricare i dati

## Avvio su Windows
1. Estrai lo ZIP.
2. Apri PowerShell nella cartella `atlas_trading_ai`.
3. Crea un ambiente virtuale:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
4. Installa le dipendenze:
   ```powershell
   pip install -r requirements.txt
   ```
5. Avvia:
   ```powershell
   streamlit run app.py
   ```
6. Si aprirà la dashboard nel browser, normalmente su `http://localhost:8501`.

## Primo utilizzo
- Il bot parte in pausa.
- Controlla la watchlist nella barra laterale.
- Premi **Avvia bot** per attivare i cicli automatici.
- Il ciclo viene eseguito ogni 5 minuti solo mentre la dashboard è aperta e il processo Streamlit è attivo.
- Il capitale iniziale è €10.000 virtuali.

## Limiti importanti
- Questo è un MVP didattico, non un sistema di investimento validato e non una promessa di rendimento.
- La strategia è deterministica e basata su regole, non un LLM né un modello addestrato a prevedere i prezzi.
- I dati Yahoo Finance possono essere ritardati, incompleti, soggetti a limiti o non disponibili; i prezzi simulati non replicano perfettamente spread, slippage, liquidità, aste o esecuzioni reali.
- L'esecuzione simulata usa il prezzo dell'ultima barra giornaliera scaricata. Non è adatta a test intraday o a valutare esecuzioni precise.
- Non contiene collegamenti a broker, API di trading, credenziali finanziarie o invio di ordini reali.
- La dashboard deve rimanere aperta per eseguire i cicli. Per un servizio sempre attivo servirà un deployment separato con monitoraggio, gestione degli errori e backup.
- Il backtest serio, i costi di transazione, il controllo dei dati survivorship/look-ahead bias e la validazione out-of-sample sono passaggi necessari prima di trarre conclusioni.

## Sicurezza
ATLAS non può eseguire operazioni reali. I limiti massimi di allocazione per posizione e drawdown sono guardrail manuali; il bot può adottare livelli di rischio inferiori in autonomia, non superarli.
