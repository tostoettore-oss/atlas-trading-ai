import sqlite3, time, math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

APP_DIR = Path(__file__).parent
DB = APP_DIR / 'atlas.db'
DEFAULT_SYMBOLS = ['SPY', 'QQQ', 'AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL', 'META']

st.set_page_config(page_title='ATLAS Trading AI', page_icon='📈', layout='wide')

# ---------- Persistence ----------
def db():
    con = sqlite3.connect(DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS positions (
            symbol TEXT PRIMARY KEY, qty REAL NOT NULL, entry REAL NOT NULL,
            stop REAL, take REAL, opened_at TEXT NOT NULL, last_price REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, symbol TEXT NOT NULL,
            side TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL,
            pnl REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
            level TEXT NOT NULL, message TEXT NOT NULL
        );
        ''')
        defaults = {'cash': '10000', 'starting_cash': '10000', 'paused': '1',
                    'symbols': ','.join(DEFAULT_SYMBOLS), 'last_cycle': '',
                    'max_position_pct': '0.15', 'hard_drawdown_pct': '0.10'}
        for k, v in defaults.items():
            c.execute('INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)', (k, v))


def get_setting(k, default=''):
    with db() as c:
        row = c.execute('SELECT value FROM settings WHERE key=?', (k,)).fetchone()
    return row['value'] if row else default


def set_setting(k, v):
    with db() as c:
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, str(v)))


def log(message, level='INFO'):
    with db() as c:
        c.execute('INSERT INTO events(ts,level,message) VALUES(?,?,?)', (datetime.now().astimezone().isoformat(timespec='seconds'), level, message))


def positions():
    with db() as c:
        return pd.read_sql_query('SELECT * FROM positions ORDER BY symbol', c)


def trades(limit=200):
    with db() as c:
        return pd.read_sql_query('SELECT * FROM trades ORDER BY id DESC LIMIT ?', c, params=(limit,))


def events(limit=100):
    with db() as c:
        return pd.read_sql_query('SELECT * FROM events ORDER BY id DESC LIMIT ?', c, params=(limit,))


# ---------- Market data & strategy ----------
def fetch_history(symbol, period='6mo', interval='1d'):
    try:
        df = yf.download(symbol, period=period, interval=interval, auto_adjust=True, progress=False, threads=False)
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        needed = {'Close', 'High', 'Low'}
        if not needed.issubset(set(df.columns)):
            return None
        return df.dropna()
    except Exception:
        return None


def get_eurusd():
    # Yahoo Finance EURUSD=X is quoted as USD per EUR.
    fx = fetch_history('EURUSD=X', period='5d', interval='1d')
    if fx is None or fx.empty:
        return None
    value = float(fx['Close'].iloc[-1])
    return value if value > 0 else None


def indicators(df):
    d = df.copy()
    close = d['Close'].astype(float)
    d['ema_fast'] = close.ewm(span=12, adjust=False).mean()
    d['ema_slow'] = close.ewm(span=26, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    d['rsi'] = 100 - (100 / (1 + rs))
    prev = close.shift(1)
    tr = pd.concat([(d['High']-d['Low']).abs(), (d['High']-prev).abs(), (d['Low']-prev).abs()], axis=1).max(axis=1)
    d['atr'] = tr.ewm(alpha=1/14, adjust=False).mean()
    return d


def get_equity(cash, pos_df, prices):
    value = float(cash)
    for _, p in pos_df.iterrows():
        px = prices.get(p['symbol'], float(p['last_price']))
        value += float(p['qty']) * float(px)
    return value


def execute_buy(symbol, price, qty, stop, take, reason):
    cash = float(get_setting('cash', '10000'))
    cost = price * qty
    if qty <= 0 or cost > cash:
        return False, 'Capitale disponibile insufficiente.'
    with db() as c:
        existing = c.execute('SELECT * FROM positions WHERE symbol=?', (symbol,)).fetchone()
        if existing:
            new_qty = float(existing['qty']) + qty
            avg = (float(existing['qty'])*float(existing['entry']) + cost) / new_qty
            c.execute('UPDATE positions SET qty=?,entry=?,stop=?,take=?,last_price=? WHERE symbol=?',
                      (new_qty, avg, stop, take, price, symbol))
        else:
            c.execute('INSERT INTO positions(symbol,qty,entry,stop,take,opened_at,last_price) VALUES(?,?,?,?,?,?,?)',
                      (symbol, qty, price, stop, take, datetime.now().astimezone().isoformat(timespec='seconds'), price))
        c.execute('INSERT INTO trades(ts,symbol,side,qty,price,pnl,reason) VALUES(?,?,?,?,?,?,?)',
                  (datetime.now().astimezone().isoformat(timespec='seconds'), symbol, 'BUY', qty, price, 0, reason))
        c.execute('UPDATE settings SET value=? WHERE key="cash"', (str(cash-cost),))
    log(f'BUY {symbol}: {qty:.4f} @ {price:.2f} — {reason}')
    return True, 'Acquisto simulato eseguito.'


def execute_sell(symbol, price, qty, reason):
    cash = float(get_setting('cash', '10000'))
    with db() as c:
        p = c.execute('SELECT * FROM positions WHERE symbol=?', (symbol,)).fetchone()
        if not p:
            return False, 'Nessuna posizione aperta.'
        qty = min(float(qty), float(p['qty']))
        pnl = (price - float(p['entry'])) * qty
        cash += price * qty
        remain = float(p['qty']) - qty
        if remain <= 1e-8:
            c.execute('DELETE FROM positions WHERE symbol=?', (symbol,))
        else:
            c.execute('UPDATE positions SET qty=?,last_price=? WHERE symbol=?', (remain, price, symbol))
        c.execute('INSERT INTO trades(ts,symbol,side,qty,price,pnl,reason) VALUES(?,?,?,?,?,?,?)',
                  (datetime.now().astimezone().isoformat(timespec='seconds'), symbol, 'SELL', qty, price, pnl, reason))
        c.execute('UPDATE settings SET value=? WHERE key="cash"', (str(cash),))
    log(f'SELL {symbol}: {qty:.4f} @ {price:.2f}; P/L {pnl:+.2f} — {reason}')
    return True, 'Vendita simulata eseguita.'


def run_cycle(symbols):
    cash = float(get_setting('cash', '10000'))
    pos = positions()
    prices = {}
    market = {}
    eurusd = get_eurusd()
    if eurusd is None:
        log('Cambio EUR/USD non disponibile: ciclo sospeso per evitare errori di valuta.', 'WARNING')
        return
    for symbol in symbols:
        hist = fetch_history(symbol)
        if hist is None or len(hist) < 40:
            log(f'Dati insufficienti/non disponibili per {symbol}; nessuna operazione.', 'WARNING')
            continue
        d = indicators(hist)
        last = d.iloc[-1]
        price_usd = float(last['Close'])
        price = price_usd / eurusd
        prices[symbol] = price
        market[symbol] = (d, last, eurusd)

    # Refresh stored marks and execute protective exits first.
    for _, p in pos.iterrows():
        symbol = p['symbol']
        if symbol not in prices:
            continue
        px = prices[symbol]
        with db() as c:
            c.execute('UPDATE positions SET last_price=? WHERE symbol=?', (px, symbol))
        stop, take = p['stop'], p['take']
        if stop is not None and not pd.isna(stop) and px <= float(stop):
            execute_sell(symbol, px, float(p['qty']), 'Stop loss automatico')
        elif take is not None and not pd.isna(take) and px >= float(take):
            execute_sell(symbol, px, float(p['qty']), 'Take profit automatico')

    # Dynamic portfolio guardrail; never increases risk after losses.
    pos = positions()
    equity = get_equity(float(get_setting('cash', '10000')), pos, prices)
    start = float(get_setting('starting_cash', '10000'))
    hard_dd = float(get_setting('hard_drawdown_pct', '0.10'))
    if equity <= start * (1 - hard_dd):
        log(f'Circuit breaker: equity {equity:.2f} sotto la soglia di drawdown {hard_dd:.1%}. Nuovi acquisti bloccati.', 'WARNING')
        set_setting('last_cycle', datetime.now().astimezone().isoformat(timespec='seconds'))
        return

    cash = float(get_setting('cash', '10000'))
    pos = positions()
    held = set(pos['symbol'].tolist()) if not pos.empty else set()
    max_pos_pct = float(get_setting('max_position_pct', '0.15'))
    for symbol, (d, last, fx_rate) in market.items():
        px = float(last['Close']) / fx_rate
        ema_f, ema_s, rsi, atr_usd = [float(last[x]) if pd.notna(last[x]) else np.nan for x in ['ema_fast','ema_slow','rsi','atr']]
        atr = atr_usd / fx_rate
        if not all(np.isfinite(x) for x in [ema_f, ema_s, rsi, atr]) or atr <= 0:
            continue
        # Conservative long-only daily strategy: trend confirmation + RSI filter.
        buy_signal = ema_f > ema_s and 45 <= rsi <= 65 and float(d['ema_fast'].iloc[-2]) <= float(d['ema_slow'].iloc[-2])
        sell_signal = ema_f < ema_s or rsi >= 78
        if symbol in held and sell_signal:
            p = positions().query('symbol == @symbol')
            if not p.empty:
                execute_sell(symbol, px, float(p.iloc[0]['qty']), 'Segnale tecnico di uscita')
            continue
        if symbol not in held and buy_signal:
            # Volatility-aware sizing: target risk shrinks as ATR/price rises.
            volatility = atr / px
            risk_pct = min(0.0025, max(0.0005, 0.0015 / max(volatility, 0.005)))
            stop_dist = max(2 * atr, px * 0.02)
            risk_budget = equity * risk_pct
            qty_by_risk = risk_budget / stop_dist
            qty_by_allocation = equity * max_pos_pct / px
            qty = min(qty_by_risk, qty_by_allocation, cash / px)
            if qty > 0 and qty * px >= 10:
                execute_buy(symbol, px, qty, px - stop_dist, px + 3 * atr, 'Incrocio EMA 12/26 + filtro RSI; sizing adattivo')
                cash = float(get_setting('cash', '10000'))
                held.add(symbol)
    set_setting('last_cycle', datetime.now().astimezone().isoformat(timespec='seconds'))
    log('Ciclo di analisi completato.')


init_db()

# ---------- Sidebar ----------
st.sidebar.title('📈 ATLAS')
st.sidebar.caption('Autonomous paper trading')
paused = get_setting('paused', '1') == '1'
if paused:
    st.sidebar.warning('BOT IN PAUSA')
else:
    st.sidebar.success('BOT ATTIVO')
if st.sidebar.button('▶ Avvia bot' if paused else '⏸ Metti in pausa', use_container_width=True):
    set_setting('paused', '0' if paused else '1')
    log('Bot avviato.' if paused else 'Bot messo in pausa.')
    st.rerun()

st.sidebar.subheader('Watchlist')
symbols_text = st.sidebar.text_area('Ticker separati da virgola', get_setting('symbols', ','.join(DEFAULT_SYMBOLS)), height=100)
if st.sidebar.button('Salva watchlist', use_container_width=True):
    clean = ','.join(dict.fromkeys(x.strip().upper() for x in symbols_text.split(',') if x.strip()))
    set_setting('symbols', clean)
    log('Watchlist aggiornata: ' + clean)
    st.rerun()

st.sidebar.subheader('Limiti massimi di sicurezza')
max_alloc = st.sidebar.slider('Allocazione massima per posizione', 5, 30, int(float(get_setting('max_position_pct','0.15'))*100), 1)
hard_dd_ui = st.sidebar.slider('Circuit breaker drawdown', 5, 20, int(float(get_setting('hard_drawdown_pct','0.10'))*100), 1)
if st.sidebar.button('Aggiorna limiti'):
    set_setting('max_position_pct', max_alloc/100)
    set_setting('hard_drawdown_pct', hard_dd_ui/100)
    log('Limiti massimi aggiornati manualmente.')

st.title('ATLAS Trading AI')
st.caption('Simulatore autonomo • dati di mercato esterni • nessun ordine reale')
st.info('La strategia iniziale è un prototipo quantitativo deterministico (EMA/RSI/ATR), non un modello AI predittivo. I ticker USA sono convertiti in EUR usando EUR/USD; i dati Yahoo Finance possono essere ritardati, incompleti o non disponibili e non sono quotazioni garantite in tempo reale. I segnali usano barre giornaliere.')

symbols = [x.strip().upper() for x in get_setting('symbols', ','.join(DEFAULT_SYMBOLS)).split(',') if x.strip()]
if not symbols:
    symbols = DEFAULT_SYMBOLS

# Auto cycle only while the app is open and bot is active.
if get_setting('paused', '1') == '0':
    last_cycle = get_setting('last_cycle', '')
    try:
        elapsed = (datetime.now().astimezone() - datetime.fromisoformat(last_cycle)).total_seconds() if last_cycle else 9999
    except Exception:
        elapsed = 9999
    if elapsed >= 300:
        with st.spinner('ATLAS sta analizzando i mercati...'):
            run_cycle(symbols)
    st.caption('Aggiornamento automatico ogni 5 minuti mentre questa pagina resta aperta.')
    st.markdown('<meta http-equiv="refresh" content="60">', unsafe_allow_html=True)

# Fetch latest visible prices for dashboard.
price_map = {}
market_rows = []
for sym in symbols:
    h = fetch_history(sym, period='3mo')
    if h is not None and len(h) > 2:
        d = indicators(h)
        r = d.iloc[-1]
        eurusd = get_eurusd()
        if eurusd is None:
            continue
        price_map[sym] = float(r['Close']) / eurusd
        market_rows.append({'Ticker': sym, 'Prezzo (€)': round(float(r['Close']) / eurusd, 2), 'RSI': round(float(r['rsi']), 1) if pd.notna(r['rsi']) else None,
                            'EMA 12': round(float(r['ema_fast']), 2), 'EMA 26': round(float(r['ema_slow']), 2),
                            'Trend': 'Positivo' if r['ema_fast'] > r['ema_slow'] else 'Negativo',
                            'Ultimo dato': str(d.index[-1])[:16]})

pos = positions()
cash = float(get_setting('cash', '10000'))
equity = get_equity(cash, pos, price_map)
start = float(get_setting('starting_cash', '10000'))
unrealized = 0.0
if not pos.empty:
    for _, p in pos.iterrows():
        px = price_map.get(p['symbol'], float(p['last_price']))
        unrealized += (px - float(p['entry'])) * float(p['qty'])
realized_df = trades(10000)
realized = float(realized_df['pnl'].sum()) if not realized_df.empty else 0.0

c1,c2,c3,c4 = st.columns(4)
c1.metric('Patrimonio virtuale', f'€{equity:,.2f}', f'{(equity/start-1)*100:+.2f}%')
c2.metric('Liquidità', f'€{cash:,.2f}')
c3.metric('P/L non realizzato', f'€{unrealized:,.2f}')
c4.metric('P/L realizzato', f'€{realized:,.2f}')

st.subheader('Mercati monitorati')
if market_rows:
    st.dataframe(pd.DataFrame(market_rows), use_container_width=True, hide_index=True)
else:
    st.warning('Nessun dato disponibile in questo momento. Verifica la connessione o i ticker.')

left, right = st.columns([1.2, 1])
with left:
    st.subheader('Posizioni aperte')
    if pos.empty:
        st.caption('Nessuna posizione aperta.')
    else:
        view = pos.copy()
        view['Prezzo attuale'] = view['symbol'].map(price_map).fillna(view['last_price'])
        view['P/L €'] = (view['Prezzo attuale'] - view['entry']) * view['qty']
        st.dataframe(view[['symbol','qty','entry','Prezzo attuale','stop','take','P/L €']], use_container_width=True, hide_index=True)
        selected = st.selectbox('Posizione da chiudere manualmente', view['symbol'].tolist())
        if st.button('Chiudi posizione selezionata', type='secondary'):
            px = price_map.get(selected)
            if px:
                p = view[view['symbol']==selected].iloc[0]
                execute_sell(selected, px, float(p['qty']), 'Chiusura manuale utente')
                st.rerun()
            else:
                st.error('Prezzo non disponibile: chiusura non eseguita.')
with right:
    st.subheader('Controllo manuale')
    st.caption('Puoi intervenire sul simulatore in qualsiasi momento.')
    manual_symbol = st.selectbox('Ticker', symbols, key='manual_symbol')
    manual_qty = st.number_input('Quantità', min_value=0.0, value=1.0, step=0.1, key='manual_qty')
    manual_price = price_map.get(manual_symbol)
    st.write(f'Prezzo di riferimento convertito in EUR: **{f"€{manual_price:,.2f}" if manual_price else "non disponibile"}**')
    if st.button('Acquisto simulato manuale'):
        if manual_price:
            execute_buy(manual_symbol, manual_price, manual_qty, manual_price*0.97, manual_price*1.06, 'Operazione manuale utente')
            st.rerun()
        else:
            st.error('Prezzo non disponibile.')

st.subheader('Storico operazioni')
t = trades(100)
if t.empty:
    st.caption('Le operazioni appariranno qui.')
else:
    st.dataframe(t, use_container_width=True, hide_index=True)

with st.expander('Registro decisioni del bot'):
    e = events(100)
    if e.empty:
        st.caption('Nessun evento registrato.')
    else:
        st.dataframe(e, use_container_width=True, hide_index=True)

st.caption(f"Ultimo ciclo: {get_setting('last_cycle', 'mai') or 'mai'} · Database locale: atlas.db")
