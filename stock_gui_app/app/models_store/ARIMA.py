# AIRIMA model for stock price forecasting 
import pandas as pd
import numpy as np
from statsmodels.tsa.stattools import adfuller
from statsmodels.tsa.arima.model import ARIMA

# Load your DataFrame with Date (index) and Close
# Example: Replace 'your_data.csv' with your actual data file
df = pd.read_csv('your_data.csv', parse_dates=['Date'], index_col='Date')

df['log_ret'] = np.log(df['Close']).diff()
series = df['log_ret'].dropna()

# Stationarity check
adf_stat, pval, *_ = adfuller(series)
# If pval < 0.05, proceed (likely stationary)

# Fit ARIMA(p,d,q) on returns (d=0 since returns are differenced)
model = ARIMA(series, order=(1,0,1))
fit = model.fit()

# Forecast N steps of returns and convert to price path
N = 30
ret_fc = fit.forecast(steps=N)
price_fc = [df['Close'].iloc[-1]]
for r in ret_fc:
    price_fc.append(price_fc[-1] * np.exp(r))
price_fc = pd.Series(price_fc[1:], index=pd.date_range(df.index[-1]+pd.Timedelta(days=1), periods=N, freq='B'))