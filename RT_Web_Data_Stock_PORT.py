import pandas as pan
import yfinance as yfi
from datetime import datetime
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import plotly.express as pe

def load(file = 'portfolio.csv'):
    try:
        portfolio = pan.read_csv(file, parse_dates=["Buy_Date"]).dropna(how='all')
        portfolio['Buy_Date'] = portfolio['Buy_Date'].fillna(pan.Timestamp('1900-01-01'))

        portfolio['Symbol'] = portfolio['Symbol'].astype(str).str.strip().str.upper()
        portfolio = portfolio[
            (portfolio['Symbol'] != '') &
            (portfolio['Symbol'] != 'NAN')
            ]

        portfolio['Shares'] = pan.to_numeric(portfolio['Shares'], errors='coerce')
        portfolio['Buy_Price'] = pan.to_numeric(portfolio['Buy_Price'], errors='coerce')
        portfolio['Total_Cost'] = portfolio['Shares'] * portfolio['Buy_Price']
        tot_holdings = portfolio['Total_Cost'].sum()
        print(f'Port Loaded Cost: ${tot_holdings:,.2f}')
        print(f"Number Of Unique Holdings: {len(portfolio)}")
        return portfolio
    except FileNotFoundError:
        print('Error: File containing data was not found!')
        return None
def live_price(tickers):
    if not tickers:
        print("There are no ticker symbols in the list")
        return None
    tickers = list(set(tickers))
    print('Data being fetched......')
    try:
        pricing = yfi.download(tickers, period = '1d', progress = True)
        if len(tickers) == 1:
            price = pricing['Close'].iloc[-1]
            current_pricing = pan.DataFrame({'Symbol': tickers, 'Current_Price': [price]})
        else:
            current_pricing = pricing['Close'].iloc[-1].reset_index()
            current_pricing.columns = ['Symbol', 'Current_Price']
        return current_pricing.dropna(subset=['Current_Price'])
    except Exception as e:
        print(f'Error fetching live prices: {e}')
        return None
def dividend_history(tickers):
    print('Fetching dividend history...')
    div_data = {}

    for t in tickers:
        try:
            stock = yfi.Ticker(t)
            divs = stock.dividends

            if not divs.empty:
                div_data[t] = divs
        except:
            continue

    return div_data
def old_price(tickers):
    tickers = list(set(tickers))
    print('Fetching historical prices...')
    try:
        data = yfi.download(tickers, period='5y', interval='1d', progress=True, auto_adjust=True)

        if len(tickers) > 1:
            old_p = data['Close']
        else:
            old_p = data['Close'].to_frame()
            old_p.columns = tickers
        old_p.index.name = 'Date'
        old_p = old_p.ffill().bfill()
        old_p = old_p.dropna(how='all')

        return old_p
    except Exception as e:
        print(f'Error: {e}')
        return None
def split_check(symbol, buy_date):
    try:
        ticker = yfi.Ticker(symbol)
        splits = ticker.splits

        if splits.empty:
            return 1.0
        if splits.index.tz is not None:
            splits.index = splits.index.tz_localize(None)
        splitted = splits[splits.index >= buy_date]

        if splitted.empty:
            return 1.0

        multiplier = splitted.prod()
        return multiplier

    except Exception as e:
        print(f'ERROR: {e}')
        return 1.0


def merge_and_calculate(portfolio, current_pricing):
    print('Merging and Calculating PnL......')

    portfolio['Symbol'] = portfolio['Symbol'].astype(str).str.strip()
    current_pricing['Symbol'] = current_pricing['Symbol'].astype(str).str.strip()

    merged = pan.merge(portfolio, current_pricing, on='Symbol', how='left')
    merged['Current_Price'] = merged['Current_Price'].fillna(0)
    merged['Buy_Date'] = pan.to_datetime(
        merged['Buy_Date'], errors='coerce'
    ).fillna(pan.Timestamp('1900-01-01'))

    today = pan.Timestamp.today()
    merged['Days_Held'] = (today - merged['Buy_Date']).dt.days.clip(lower=0)

    print("Calculating dividends earned...")
    dividend_results = []
    adjusted_shares_list = []
    adjusted_buy_price_list = []

    for _, row in merged.iterrows():
        symbol = row['Symbol']
        shares = row['Shares']
        buy_price = row['Buy_Price']
        buy_date = row['Buy_Date']

        split_mult = split_check(symbol, buy_date)

        adjusted_shares = shares * split_mult
        adj_buy_price = buy_price / split_mult if split_mult != 0 else buy_price

        adjusted_shares_list.append(adjusted_shares)
        adjusted_buy_price_list.append(adj_buy_price)
        dividends_earned = 0.0
        try:
            ticker = yfi.Ticker(symbol)
            divs = ticker.dividends

            if not divs.empty:
                divs.index = divs.index.tz_localize(None)
                divs = divs[divs.index >= buy_date]
                dividends_earned = divs.sum() * adjusted_shares
        except Exception as e:
            print(f"Dividend error for {symbol}: {e}")

        dividend_results.append(dividends_earned)
    merged['Adj_Shares'] = adjusted_shares_list
    merged['Adj_Buy_Price'] = adjusted_buy_price_list
    merged['Dividends_Earned'] = dividend_results

    merged['Current_Value'] = merged['Adj_Shares'] * merged['Current_Price']
    merged['Adj_Total_Cost'] = merged['Adj_Shares'] * merged['Adj_Buy_Price']
    merged['PnL_Dollars'] = merged['Current_Value'] - merged['Adj_Total_Cost']

    merged['PnL_Percent'] = (
            merged['PnL_Dollars']
            .divide(merged['Adj_Total_Cost'])
            .fillna(0)
            .where(merged['Adj_Total_Cost'] != 0, 0) * 100
        )

    total_val = merged['Current_Value'].sum()
    total_divs = merged['Dividends_Earned'].sum()

    print(
    f'Portfolio Value: ${total_val:,.2f}\n'
    f'Total Dividends: ${total_divs:,.2f}'
    )

    return merged
def calculate_return(old_p, portfolio, dividends):
    print('Calculating Historical Dollar Value...')
    dollar_perf = pan.DataFrame(0, index=old_p.index, columns=old_p.columns)

    for _, row in portfolio.iterrows():
        ticker = row['Symbol']
        shares = row.get('Adj_Shares', row['Shares'])
        buy_date = pan.to_datetime(row['Buy_Date'], errors='coerce')

        if pan.isna(buy_date):
            buy_date = pan.Timestamp('1900-01-01')

        if ticker not in old_p.columns or shares <= 0:
            continue

        valid_prices = old_p[ticker].copy()
        valid_prices.loc[valid_prices.index < buy_date] = 0

        dollar_perf[ticker] += valid_prices * shares

    div_cash = pan.Series(0, index=dollar_perf.index)

    for ticker, div_series in dividends.items():
        if ticker not in portfolio['Symbol'].values:
            continue

        base_shares = portfolio.loc[portfolio['Symbol'] == ticker, 'Shares'].sum()
        buy_date = portfolio.loc[portfolio['Symbol'] == ticker, 'Buy_Date'].min()

        div_series = div_series.copy()
        div_series.index = div_series.index.tz_localize(None)

        div_series = div_series[div_series.index >= buy_date]

        aligned = div_series.reindex(dollar_perf.index).fillna(0)

        div_cash += aligned * base_shares

    div_cash_cumulative = div_cash.cumsum()

    dollar_perf = dollar_perf.fillna(0)
    dollar_perf['TOTAL_MARKET_VALUE'] = dollar_perf.sum(axis=1)
    dollar_perf['TOTAL_WITH_DIVIDENDS'] = dollar_perf['TOTAL_MARKET_VALUE'] + div_cash_cumulative

    return dollar_perf
def add_technical_indicators(df):

    price = df['TOTAL_WITH_DIVIDENDS']

    df['SMA_50'] = price.rolling(window=50).mean()
    df['SMA_200'] = price.rolling(window=200).mean()

    df['EMA_50'] = price.ewm(span=50, adjust=False).mean()

    delta = price.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / avg_loss
    df['RSI'] = 100 - (100 / (1 + rs))

    ema_fast = price.ewm(span=12, adjust=False).mean()
    ema_slow = price.ewm(span=26, adjust=False).mean()
    df['MACD'] = ema_fast - ema_slow
    df['MACD_SIGNAL'] = df['MACD'].ewm(span=9, adjust=False).mean()

    return df
def plotly_graph(df_values):
    print('Generating Performance Graph.....')

    df_values = df_values.reset_index()

    if 'Date' not in df_values.columns:
        df_values.rename(columns={df_values.columns[0]: 'Date'}, inplace=True)

    df_values = df_values.replace([pan.NA, float('inf'), float('-inf')], 0).fillna(0)
    indicator_cols = [
        'TOTAL_MARKET_VALUE',
        'TOTAL_WITH_DIVIDENDS',
        'SMA_50',
        'SMA_200',
        'EMA_50',
        'RSI',
        'MACD',
        'MACD_SIGNAL'
    ]

    ticker_cols = [
        col for col in df_values.columns
        if col not in indicator_cols and col != 'Date'
    ]

    melt_data = df_values.melt(
        id_vars='Date',
        var_name='Ticker',
        value_name='Value'
    )

    fig = pe.line(
        melt_data,
        x='Date',
        y='Value',
        color='Ticker',
        title='Stock Portfolio Analyzer',
        template='plotly_dark'
    )

    fig = make_subplots(
        rows=4, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.04,
        row_heights=[0.35, 0.35, 0.15, 0.15],
        subplot_titles=(
            "Individual Positions",
            "Portfolio + Trend Indicators",
            "RSI",
            "MACD"
        )
    )

    for ticker in ticker_cols:
        fig.add_trace(go.Scatter(
            x=df_values['Date'],
            y=df_values[ticker],
            name=ticker,
            mode='lines',
            opacity=0.6
        ), row=1, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['TOTAL_WITH_DIVIDENDS'],
        name="Portfolio Total",
        line=dict(width=4)
        ), row=2, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['SMA_50'],
        name="SMA 50",
        line=dict(dash="dot")
        ), row=2, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['SMA_200'],
        name="SMA 200",
        line=dict(dash="dash")
        ), row=2, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['EMA_50'],
        name="EMA 50"
        ), row=2, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['RSI'],
        name="RSI"
        ), row=3, col=1)

    fig.add_hline(y=70, row=3, col=1)
    fig.add_hline(y=30, row=3, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['MACD'],
        name="MACD"
    ), row=4, col=1)

    fig.add_trace(go.Scatter(
        x=df_values['Date'],
        y=df_values['MACD_SIGNAL'],
        name="MACD Signal"
    ), row=4, col=1)

    fig.update_layout(
        template = 'plotly_dark',
        hovermode='x',
        yaxis_title="Market Value ($)",
        yaxis_tickprefix="$",
        yaxis_tickformat=",",
        height=1100
    )

    fig.update_traces(hovertemplate='<b>%{fullData.name}</b><br>Date: %{x}<br>Value: $%{y:,.2f}<extra></extra>')

    fig.write_html('stock_performance_chart.html')
    print('Complete !!!')
def gen_table(total_port):
    print('Generating port table in HTML.....')
    display = total_port[
        ['Symbol', 'Adj_Shares', 'Buy_Price', 'Buy_Date', 'Days_Held','Total_Cost', 'Current_Price', 'Current_Value', 'Dividends_Earned', 'PnL_Dollars',
         'PnL_Percent']].copy()

    display.columns = [
        'Symbol',
        'Shares',
        'Buy Price',
        'Buy Date',
        'Days Held',
        'Total Cost',
        'Current Price',
        'Current Value',
        'Dividends',
        'PnL ($)',
        'PnL (%)'
    ]

    def date_format(val):
        if pan.isna(val):
            return '-'
        return pan.to_datetime(val).strftime('%Y-%m-%d')
    def currency_format(val):
        if pan.isna(val):
            return '-'
        return f'${val:,.2f}'
    def percent_format(val):
        if pan.isna(val):
            return '-'
        return f'{val:,.2f}%'

    f_dict = {
        'Shares': '{:,.0f}'.format,
        'Buy Price': currency_format,
        'Buy Date': date_format,
        'Total Cost': currency_format,
        'Current Price': currency_format,
        'Current Value': currency_format,
        'Dividends': currency_format,
        'PnL ($)': currency_format,
        'PnL (%)': percent_format
    }
    html_table = display.to_html(index = False, classes = 'portfolio-table', formatters = f_dict)
    print('HTML Table Generated')
    return html_table
def final_html_page(html_table, total_market_value, portfolio_pnl_dollar, portfolio_pnl_percent, total_dividends):
    print('Assembling File.....')
    html_template = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title> Python Portfolio Analyzer </title>

        <link href="https://fonts.googleapis.com/css2?family=Rubik+Dirt&family=Space+Mono:wght@400;700&display=swap" rel="stylesheet">

        <link rel="stylesheet" href="style.css">
    </head>
    <body>
        <header>
            <h1>STOCK PORT</h1>
            <p>Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S EST')}</p>
        </header>
        <section id="portfolio-summary">
            <h2>Total Portfolio Value</h2>
            <h1>${total_market_value + total_dividends:,.2f}</h1>
            <h3 id="portfolio-pnl">
            PnL: ${portfolio_pnl_dollar:,.2f} ({portfolio_pnl_percent:,.2f}%)
            </h3>
        </section>
        <section id="valuation-table">
            <h2> Current Holdings </h2>
            {html_table}
        </section>
        <section id="performance-chart">
            <h2> Historical Performance </h2>
            <iframe src="stock_performance_chart.html" width="100%" height="550" frameborder="0"></iframe>
        </section>
        <footer>
            <p>&copy; Built by Ethan {datetime.now().year}</p>
        </footer>
        <script>
            function applyPnLColors() {{
                const rows = document.querySelectorAll('.portfolio-table tbody tr');
                
                rows.forEach(row => {{
                    const pnlDollarCell = row.cells[9];
                    const pnlPercentCell = row.cells[10];
                    
                    if (pnlDollarCell && pnlPercentCell) {{
                        const text = pnlDollarCell.textContent;
                        
                        if (text.includes('-')) {{
                            pnlDollarCell.style.color = '#FF4136'; 
                            pnlPercentCell.style.color = '#FF4136';
                        }} 
                        else if (!text.includes('$0.00')) {{
                            pnlDollarCell.style.color = '#13C4A5';
                            pnlPercentCell.style.color = '#13C4A5';
                        }}
                    }}
                }});
                const portfolioPnL = document.getElementById('portfolio-pnl');
                if (portfolioPnL) {{
                    if (portfolioPnL.textContent.includes('-')) {{
                        portfolioPnL.style.color = '#FF4136';
                    }} else {{
                        portfolioPnL.style.color = '#13C4A5';
                    }}
                }}
            }}
            
            window.onload = applyPnLColors;
        </script>
    </body>
    </html>
    """
    with open("index.html", "w") as file:
        file.write(html_template)
    print('SUCCESSFULLY GENERATED')
def main():
    print('--- PORTFOLIO DASHBOARD START ---')
    port = load()

    if port is not None:
        tickers = port['Symbol'].tolist()
        prices = live_price(tickers)

        if prices is not None:
            total_port = merge_and_calculate(port, prices)

            hist = old_price(tickers)
            divs = dividend_history(tickers)

            if hist is not None and not hist.empty:
                dollar_hist = calculate_return(hist, total_port, divs)
                dollar_hist = add_technical_indicators(dollar_hist)
                plotly_graph(dollar_hist)
            else:
                print('Graph Generation Failed')

            total_market_value = total_port['Current_Value'].sum()
            total_invested = total_port['Adj_Total_Cost'].sum()
            total_dividends = total_port['Dividends_Earned'].sum()
            portfolio_pnl_dollar = (total_market_value + total_dividends) - total_invested
            portfolio_pnl_percent = (
                (portfolio_pnl_dollar / total_invested) * 100
                if total_invested != 0 else 0
            )
            html_table_content = gen_table(total_port)
            final_html_page(
                html_table_content,
                total_market_value,
                portfolio_pnl_dollar,
                portfolio_pnl_percent,
                total_dividends
            )
            print('SUCCESS')


if __name__ == '__main__':
    main()