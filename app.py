import os
import time
import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request
import yfinance as yf
from sklearn.preprocessing import StandardScaler
from sklearn.decomposition import PCA
from sklearn.cluster import KMeans, AgglomerativeClustering
from sklearn.metrics import silhouette_score, davies_bouldin_score
import scipy.cluster.hierarchy as sch

from intelligence.company_mapper import NIFTY_50_COMPANIES
from intelligence.regime_stability import (
    compute_regime_transitions,
    evaluate_walk_forward_stability,
)
from intelligence.technical_analysis import compute_rsi

app = Flask(__name__)

# Register AI Market Intelligence blueprint (keeps all existing routes untouched)
from intelligence.api_routes import intel_bp  # noqa: E402
app.register_blueprint(intel_bp)

# In-Memory Raw Data Cache (preserves downloads to support instant parameter sliders)
_RAW_PRICE_CACHE = {}
_CUSTOM_PRICE_CACHE = None

# Tickers config
BENCHMARK_TICKER = "^NSEI"

# Default cached preset tickers (fast initial load) + full Nifty 50 catalog
STOCK_TICKERS = [
    "RELIANCE.NS",
    "TCS.NS",
    "HDFCBANK.NS",
    "INFY.NS",
    "ICICIBANK.NS",
    "WIPRO.NS",
    "BAJFINANCE.NS",
    "MARUTI.NS"
]

ALL_NIFTY_50_TICKERS = [c["ticker"] for c in NIFTY_50_COMPANIES]

SHORT_NAMES = {c["ticker"]: c["nse_symbol"] for c in NIFTY_50_COMPANIES}
SHORT_NAMES.update({
    "RELIANCE.NS": "Reliance",
    "TCS.NS": "TCS",
    "HDFCBANK.NS": "HDFC Bank",
    "INFY.NS": "Infosys",
    "ICICIBANK.NS": "ICICI Bank",
    "WIPRO.NS": "Wipro",
    "BAJFINANCE.NS": "Bajaj Fin",
    "MARUTI.NS": "Maruti"
})

def load_raw_data_if_needed():
    global _RAW_PRICE_CACHE
    if _RAW_PRICE_CACHE:
        return
        
    data_dir = os.path.join(os.path.dirname(__file__), 'data')
    
    # 1. Load Nifty 50
    loaded_bench = False
    try:
        csv_path = os.path.join(data_dir, 'nsei.csv')
        if os.path.exists(csv_path):
            df_bench = pd.read_csv(csv_path)
            df_bench['Date'] = pd.to_datetime(df_bench['Date'])
            df_bench['Close'] = df_bench['Close'].astype(float)
            _RAW_PRICE_CACHE[BENCHMARK_TICKER] = df_bench[['Date', 'Close']].copy()
            print(f"    - Preloaded benchmark {BENCHMARK_TICKER} from local cache")
            loaded_bench = True
    except Exception as e:
        print(f"[!] Error preloading local benchmark {BENCHMARK_TICKER}: {e}")
        
    if not loaded_bench:
        print(f"[*] Pre-downloading Nifty 50 {BENCHMARK_TICKER} from yfinance...")
        try:
            df_bench = yf.download(BENCHMARK_TICKER, start="2010-01-01", auto_adjust=True, progress=False)
            if not df_bench.empty:
                df_bench = df_bench.reset_index()
                if isinstance(df_bench.columns, pd.MultiIndex):
                    df_bench.columns = [col[0] for col in df_bench.columns]
                df_bench['Date'] = pd.to_datetime(df_bench['Date'])
                df_bench['Close'] = df_bench['Close'].astype(float)
                _RAW_PRICE_CACHE[BENCHMARK_TICKER] = df_bench[['Date', 'Close']].copy()
                print(f"    - Downloaded benchmark {BENCHMARK_TICKER}")
        except Exception as e:
            print(f"[!] Error preloading benchmark {BENCHMARK_TICKER} from yfinance: {e}")
        
    # 2. Load 8 Stocks
    for ticker in STOCK_TICKERS:
        loaded_stock = False
        filename = ticker.split(".")[0].lower() + ".csv"
        csv_path = os.path.join(data_dir, filename)
        
        try:
            if os.path.exists(csv_path):
                df_stock = pd.read_csv(csv_path)
                df_stock['Date'] = pd.to_datetime(df_stock['Date'])
                df_stock['Close'] = df_stock['Close'].astype(float)
                _RAW_PRICE_CACHE[ticker] = df_stock[['Date', 'Close']].copy()
                print(f"    - Preloaded stock {ticker} from local cache")
                loaded_stock = True
        except Exception as e:
            print(f"[!] Error preloading local stock {ticker}: {e}")
            
        if not loaded_stock:
            print(f"[*] Pre-downloading stock {ticker} from yfinance...")
            try:
                df_stock = yf.download(ticker, start="2010-01-01", auto_adjust=True, progress=False)
                if not df_stock.empty:
                    df_stock = df_stock.reset_index()
                    if isinstance(df_stock.columns, pd.MultiIndex):
                        df_stock.columns = [col[0] for col in df_stock.columns]
                    df_stock['Date'] = pd.to_datetime(df_stock['Date'])
                    df_stock['Close'] = df_stock['Close'].astype(float)
                    _RAW_PRICE_CACHE[ticker] = df_stock[['Date', 'Close']].copy()
                    print(f"    - Downloaded stock {ticker}")
            except Exception as e:
                print(f"[!] Error preloading stock {ticker} from yfinance: {e}")

def validate_regime_params(k, vol_win, ret_win, mom_win, rsi_win, mode="portfolio"):
    """Validate user-controlled quantitative model parameters."""
    if not (2 <= k <= 8):
        raise ValueError("Parameter 'k' must be between 2 and 8.")
    if not (5 <= vol_win <= 120):
        raise ValueError("Parameter 'vol_win' must be between 5 and 120.")
    if not (5 <= ret_win <= 120):
        raise ValueError("Parameter 'ret_win' must be between 5 and 120.")
    if not (10 <= mom_win <= 252):
        raise ValueError("Parameter 'mom_win' must be between 10 and 252.")
    if not (5 <= rsi_win <= 50):
        raise ValueError("Parameter 'rsi_win' must be between 5 and 50.")
    if mode not in ("portfolio", "index", "individual"):
        raise ValueError("Parameter 'mode' must be one of: portfolio, index, individual.")


def run_regime_pipeline(k, vol_win, ret_win, mom_win, rsi_win, selected_stocks, benchmark_ticker=None, mode="portfolio"):
    global _RAW_PRICE_CACHE, _CUSTOM_PRICE_CACHE

    # 1. Check if we use custom uploaded data or default presets
    if _CUSTOM_PRICE_CACHE is not None:
        df_source = _CUSTOM_PRICE_CACHE['df'].copy()
        loaded_stocks = [s for s in selected_stocks if s in _CUSTOM_PRICE_CACHE['stock_tickers'] and s in df_source.columns]
        if not loaded_stocks:
            loaded_stocks = [s for s in _CUSTOM_PRICE_CACHE['stock_tickers'] if s in df_source.columns]
        short_names = _CUSTOM_PRICE_CACHE['short_names']
        if benchmark_ticker and benchmark_ticker in df_source.columns:
            benchmark_col = benchmark_ticker
        else:
            benchmark_col = 'Nifty50'
    else:
        load_raw_data_if_needed()
        if BENCHMARK_TICKER not in _RAW_PRICE_CACHE:
            raise ValueError("Benchmark data not preloaded.")
            
        df_source = _RAW_PRICE_CACHE[BENCHMARK_TICKER].rename(columns={'Close': 'Nifty50'})
        loaded_stocks = [s for s in selected_stocks if s in _RAW_PRICE_CACHE]
        short_names = SHORT_NAMES
        
        # Merge selected stocks
        for ticker in loaded_stocks:
            temp_df = _RAW_PRICE_CACHE[ticker][['Date', 'Close']].rename(columns={'Close': ticker})
            df_source = pd.merge(df_source, temp_df, on='Date', how='inner')
            
        df_source = df_source.sort_values('Date').reset_index(drop=True)
        if benchmark_ticker and benchmark_ticker in df_source.columns:
            benchmark_col = benchmark_ticker
        else:
            benchmark_col = 'Nifty50'

    if len(loaded_stocks) == 0:
        raise ValueError("No active stocks selected or available for feature averaging.")

    # Determine which series drive the regime clustering (index / individual / portfolio)
    if mode == "index":
        regime_drivers = [benchmark_col]
    elif mode == "individual" and benchmark_ticker and benchmark_ticker in df_source.columns:
        regime_drivers = [benchmark_ticker]
    else:
        regime_drivers = loaded_stocks

    # 2. Compute rolling indicators per driver series
    stock_features = {}
    for ticker in regime_drivers:
        prices = df_source[ticker]
        
        log_ret = np.log(prices / prices.shift(1))
        vol_21 = log_ret.rolling(window=vol_win).std() * np.sqrt(252)
        mean_ret_21 = log_ret.rolling(window=ret_win).mean() * 252
        mom_63 = np.log(prices / prices.shift(mom_win))
        rsi_14 = compute_rsi(prices, window=rsi_win)
        
        ma_50 = prices.rolling(window=50).mean()
        ma_200 = prices.rolling(window=200).mean()
        ma_50_200 = ma_50 / ma_200
        
        stock_features[ticker] = {
            'log_ret': log_ret,
            'vol_21': vol_21,
            'mean_ret_21': mean_ret_21,
            'mom_63': mom_63,
            'rsi_14': rsi_14,
            'ma_50_200': ma_50_200
        }

    # 3. Compile composite features by averaging across driver assets
    feature_cols = ['log_ret', 'vol_21', 'mean_ret_21', 'mom_63', 'rsi_14', 'ma_50_200']
    # Deduplicate benchmark_col when it is one of the selected stocks to avoid duplicate columns
    base_cols = ['Date', benchmark_col] + [s for s in loaded_stocks if s != benchmark_col]
    df_features = df_source[base_cols].copy()
    
    for feat in feature_cols:
        series_list = [stock_features[ticker][feat] for ticker in regime_drivers]
        df_features[feat] = pd.concat(series_list, axis=1).mean(axis=1)

    # 4. Pairwise stock returns correlation matrix
    returns_df = df_features[loaded_stocks].pct_change().dropna()
    if not returns_df.empty:
        corr_matrix = returns_df.corr().values
        short_labels = [short_names.get(t, t) for t in loaded_stocks]
    else:
        corr_matrix = np.ones((len(loaded_stocks), len(loaded_stocks)))
        short_labels = [short_names.get(t, t) for t in loaded_stocks]
        
    correlation_data = {
        'matrix': corr_matrix.tolist(),
        'labels': short_labels
    }

    # Drop NaNs
    df_clean = df_features.dropna().reset_index(drop=True)
    total_days = len(df_clean)
    
    if total_days < k + 10:
        raise ValueError(f"Aligned dataset size ({total_days} days) is too small for the selected lookback windows.")

    # 5. Standardization
    X = df_clean[feature_cols].values
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    # 6. PCA (Variance loaders & coordinates)
    pca_full = PCA()
    pca_full.fit(X_scaled)
    pca_var = pca_full.explained_variance_ratio_.tolist()
    
    pca_2 = PCA(n_components=2)
    X_pca_2 = pca_2.fit_transform(X_scaled)
    df_clean['PC1'] = X_pca_2[:, 0]
    df_clean['PC2'] = X_pca_2[:, 1]

    # 7. K-Means Optimization Curves (k=2 to 8)
    elbow_data = []
    for temp_k in range(2, 9):
        if total_days < temp_k:
            continue
        km = KMeans(n_clusters=temp_k, random_state=42, n_init=10)
        km_labels = km.fit_predict(X_scaled)
        inertia = float(km.inertia_)
        sil = float(silhouette_score(X_scaled, km_labels))
        elbow_data.append({
            'k': temp_k,
            'inertia': inertia,
            'silhouette': sil
        })

    # 8. Forced K-Means (K=k) & Centroid return-sorting dynamic label map
    kmeans_k = KMeans(n_clusters=k, random_state=42, n_init=10)
    kmeans_k.fit(X_scaled)
    labels_k = kmeans_k.labels_
    
    cluster_returns = []
    for c in range(k):
        mask = (labels_k == c)
        avg_ret = df_clean.loc[mask, 'mean_ret_21'].mean()
        cluster_returns.append((c, avg_ret))
        
    # Sort cluster IDs by return ascending
    sorted_clusters = sorted(cluster_returns, key=lambda x: x[1])
    label_map = {sorted_clusters[idx][0]: idx for idx in range(k)}
    df_clean['Regime'] = [label_map[l] for l in labels_k]

    # 9. Summary metrics + walk-forward stability evaluation (no look-ahead bias)
    final_regimes = df_clean['Regime'].values
    silhouette = float(silhouette_score(X_scaled, final_regimes))
    db_index = float(davies_bouldin_score(X_scaled, final_regimes))
    pc1_pct = float(pca_var[0] * 100)
    pc2_pct = float(pca_var[1] * 100)
    pc_cum_pct = pc1_pct + pc2_pct
    stability = evaluate_walk_forward_stability(X, k=k)
    in_sample_transitions = compute_regime_transitions(final_regimes)
    
    metrics = {
        'silhouette': silhouette,
        'db_index': db_index,
        'pc1_pct': pc1_pct,
        'pc_cum_pct': pc_cum_pct,
        'total_days': int(total_days),
        'regime_mode': mode,
        'transition_rate': in_sample_transitions['transition_rate'],
        'avg_persistence_days': in_sample_transitions['avg_persistence_days'],
    }

    # 10. Ward Linkage Hierarchical resampled
    df_monthly = df_clean.set_index('Date').resample('ME').mean().reset_index()
    X_monthly = df_monthly[feature_cols].values
    X_monthly_scaled = StandardScaler().fit_transform(X_monthly)
    linkage_matrix = sch.linkage(X_monthly_scaled, method='ward')

    # 11. Format Payload every 5th row
    df_5th = df_clean.iloc[::5]
    price_data = []
    for _, row in df_5th.iterrows():
        price_data.append({
            'date': row['Date'].strftime('%Y-%m-%d'),
            'price': float(row[benchmark_col]),
            'regime': int(row['Regime']),
            'volatility': float(row['vol_21']),
            'rsi': float(row['rsi_14'])
        })
        
    stock_data = {}
    for ticker in loaded_stocks:
        stock_data[ticker] = df_5th[ticker].astype(float).round(2).tolist()

    # PCA 800 sample
    df_pca_sample = df_clean.sample(n=min(800, len(df_clean)), random_state=42).sort_index()
    pca_data = []
    for _, row in df_pca_sample.iterrows():
        pca_data.append({
            'pc1': float(row['PC1']),
            'pc2': float(row['PC2']),
            'regime': int(row['Regime'])
        })

    # Pie shares
    regime_counts = df_clean['Regime'].value_counts()
    regime_names = {0: 'bear', 1: 'sideways', 2: 'bull'}
    pie_data = {}
    for c in range(k):
        key = regime_names.get(c, f"regime_{c}")
        pie_data[key] = float((regime_counts.get(c, 0) / total_days) * 100)

    # Summary table data
    summary_data = []
    for c in range(k):
        mask = (df_clean['Regime'] == c)
        df_r = df_clean[mask]
        
        count = len(df_r)
        pct = (count / total_days) * 100
        
        avg_ret = df_r['mean_ret_21'].mean() * 100
        avg_vol = df_r['vol_21'].mean() * 100
        avg_rsi = df_r['rsi_14'].mean()
        
        name_val = "Bear" if c == 0 else ("Sideways" if (c == 1 and k == 3) else ("Bull" if c == k - 1 else f"Regime {c}"))
        
        summary_data.append({
            'regime': c,
            'name': name_val,
            'days': int(count),
            'pct': float(pct),
            'avg_ret': float(avg_ret),
            'avg_vol': float(avg_vol),
            'avg_rsi': float(avg_rsi)
        })

    latest_prices = {}
    for ticker in loaded_stocks:
        s = df_source[ticker].dropna()
        if len(s) >= 1:
            last_p = float(s.iloc[-1])
            prev_p = float(s.iloc[-2]) if len(s) >= 2 else last_p
            chg = ((last_p - prev_p) / prev_p * 100.0) if prev_p else 0.0
            latest_prices[ticker] = {
                'price': round(last_p, 2),
                'daily_change_pct': round(chg, 2),
                'date': df_source['Date'].iloc[-1].strftime('%Y-%m-%d') if 'Date' in df_source.columns else None,
            }

    return {
        'price_data': price_data,
        'stock_data': stock_data,
        'stock_labels': {t: short_names.get(t, t) for t in loaded_stocks},
        'latest_prices': latest_prices,
        'regime_mode': mode,
        'available_nifty50': ALL_NIFTY_50_TICKERS,
        'stability': stability,
        'pca_data': pca_data,
        'pie_data': pie_data,
        'summary_data': summary_data,
        'elbow_data': elbow_data,
        'pca_var': pca_var,
        'correlation_matrix': correlation_data,
        'metrics': metrics,
        'total_days': total_days
    }

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/data')
def get_data():
    try:
        # Check if we need to reset the custom CSV dataset
        if request.args.get('reset', 'false').lower() == 'true':
            global _CUSTOM_PRICE_CACHE
            _CUSTOM_PRICE_CACHE = None
            
        # Parse & validate lookback and clustering parameters
        try:
            k = int(request.args.get('k', 3))
            vol_win = int(request.args.get('vol_win', 21))
            ret_win = int(request.args.get('ret_win', 21))
            mom_win = int(request.args.get('mom_win', 63))
            rsi_win = int(request.args.get('rsi_win', 14))
        except (TypeError, ValueError):
            return jsonify({'error': 'Model parameters k, vol_win, ret_win, mom_win, rsi_win must be integers.'}), 400

        mode = request.args.get('mode', 'portfolio').strip().lower()
        try:
            validate_regime_params(k, vol_win, ret_win, mom_win, rsi_win, mode=mode)
        except ValueError as ve:
            return jsonify({'error': str(ve)}), 400
        
        # Parse selected stock list
        stocks_param = request.args.get('stocks', '')
        if stocks_param:
            selected_stocks = [s.strip() for s in stocks_param.split(',')]
        else:
            if _CUSTOM_PRICE_CACHE is not None:
                selected_stocks = _CUSTOM_PRICE_CACHE['stock_tickers']
            else:
                selected_stocks = STOCK_TICKERS

        # Parse benchmark focus ticker
        benchmark_ticker = request.args.get('benchmark', '').strip()

        # Run pipeline dynamically in-memory (takes <15ms)
        data = run_regime_pipeline(k, vol_win, ret_win, mom_win, rsi_win, selected_stocks, benchmark_ticker, mode=mode)
        return jsonify(data)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

@app.route('/api/upload', methods=['POST'])
def upload_file():
    global _CUSTOM_PRICE_CACHE
    if 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Empty file selected'}), 400
        
    try:
        df = pd.read_csv(file)
        
        # Locate date column
        date_col = None
        for c in df.columns:
            if 'date' in c.lower() or 'time' in c.lower() or 'timestamp' in c.lower():
                date_col = c
                break
        if date_col is None:
            return jsonify({'error': 'Could not find a Date column in CSV.'}), 400
            
        df['Date'] = pd.to_datetime(df[date_col])
        
        # Collect numeric price columns
        price_cols = []
        for c in df.columns:
            if c == date_col or c == 'Date':
                continue
            if pd.api.types.is_numeric_dtype(df[c]):
                price_cols.append(c)
                
        if not price_cols:
            return jsonify({'error': 'No numeric price columns found.'}), 400
            
        df = df.sort_values('Date').reset_index(drop=True)
        df_clean = df[['Date'] + price_cols].dropna()
        
        if len(df_clean) < 100:
            return jsonify({'error': 'Dataset is too small (requires at least 100 rows).'}), 400
            
        if len(price_cols) == 1:
            # Single asset mode: clone price column to serve as benchmark index
            ticker = price_cols[0]
            df_clean = df_clean.rename(columns={ticker: 'Close'})
            df_clean['Nifty50'] = df_clean['Close']
            _CUSTOM_PRICE_CACHE = {
                'df': df_clean[['Date', 'Nifty50', 'Close']].copy(),
                'stock_tickers': ['Close'],
                'short_names': {'Close': ticker[:12]}
            }
        else:
            # Multi asset mode: treat first column as index, remaining as stocks
            bench = price_cols[0]
            df_clean = df_clean.rename(columns={bench: 'Nifty50'})
            stocks = price_cols[1:]
            _CUSTOM_PRICE_CACHE = {
                'df': df_clean[['Date', 'Nifty50'] + stocks].copy(),
                'stock_tickers': stocks,
                'short_names': {s: s[:12] for s in stocks}
            }
            
        return jsonify({'success': True, 'stocks': _CUSTOM_PRICE_CACHE['stock_tickers']})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': f"Failed to parse CSV: {str(e)}"}), 500

@app.route('/api/add_ticker')
def add_ticker():
    ticker = request.args.get('ticker', '').strip().upper()
    if not ticker:
        return jsonify({'error': 'No ticker provided'}), 400
        
    global _RAW_PRICE_CACHE
    if ticker in _RAW_PRICE_CACHE:
        return jsonify({'success': True, 'ticker': ticker, 'name': SHORT_NAMES.get(ticker, ticker)})
        
    try:
        # Download from yfinance using dynamic end date & adjusted prices
        df_stock = yf.download(ticker, start="2010-01-01", auto_adjust=True, progress=False)
        if df_stock.empty:
            return jsonify({'error': f'No data found for ticker {ticker}'}), 400
            
        df_stock = df_stock.reset_index()
        if isinstance(df_stock.columns, pd.MultiIndex):
            df_stock.columns = [col[0] for col in df_stock.columns]
        df_stock['Date'] = pd.to_datetime(df_stock['Date'])
        df_stock['Close'] = df_stock['Close'].astype(float)
        _RAW_PRICE_CACHE[ticker] = df_stock[['Date', 'Close']].copy()
        
        # Get short name
        try:
            info = yf.Ticker(ticker).info
            short_name = info.get('shortName', ticker)
            short_name = short_name.replace('Industries', '').replace('Limited', '').replace('Ltd', '').strip()
            short_name = short_name[:12]
        except Exception:
            short_name = ticker[:12]
            
        SHORT_NAMES[ticker] = short_name
        return jsonify({'success': True, 'ticker': ticker, 'name': short_name})
    except Exception as e:
        return jsonify({'error': f'Failed to download ticker {ticker}: {str(e)}'}), 500

if __name__ == '__main__':
    app.run(debug=True, host='127.0.0.1', port=5000)
