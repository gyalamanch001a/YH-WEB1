# LSTM model for stock price forecasting
import numpy as np
import pandas as pd
from sklearn.preprocessing import MinMaxScaler
from tensorflow import keras

# Load your stock data into a DataFrame called df
# Example: df = pd.read_csv('your_stock_data.csv', index_col=0, parse_dates=True)
df = pd.read_csv('your_stock_data.csv', index_col=0, parse_dates=True)

# Features: Close, log_ret, rolling_vol
df['log_ret'] = np.log(df['Close']).diff()
df['rolling_vol'] = df['log_ret'].rolling(20).std()
df = df.dropna()

features = df[['Close','log_ret','rolling_vol']].values
scaler = MinMaxScaler()
X_scaled = scaler.fit_transform(features)

# Build sequences (lookback = 60 days)
lookback = 60
X, y = [], []
for i in range(lookback, len(X_scaled)):
    X.append(X_scaled[i-lookback:i])
    y.append(X_scaled[i, 0])  # predict scaled Close
X, y = np.array(X), np.array(y)

# Train/validation split
split = int(len(X)*0.8)
X_train, X_val = X[:split], X[split:]
y_train, y_val = y[:split], y[split:]

# Model
model = keras.Sequential([
    keras.layers.Input(shape=(lookback, X.shape[-1])),
    keras.layers.LSTM(64, return_sequences=True),
    keras.layers.Dropout(0.2),
    keras.layers.LSTM(32),
    keras.layers.Dense(1)
])
model.compile(optimizer='adam', loss='mae')
model.fit(X_train, y_train, epochs=30, batch_size=32, validation_data=(X_val, y_val), verbose=0)

# Forecast next 30 days recursively
last_seq = X_scaled[-lookback:].copy()
preds_scaled = []
for _ in range(30):
    pred = model.predict(last_seq[np.newaxis, ...], verbose=0)[0,0]
    preds_scaled.append(pred)
    next_vec = last_seq[-1].copy()
    next_vec[0] = pred  # update Close with predicted scaled value
    last_seq = np.vstack([last_seq[1:], next_vec])

# Inverse transform Close using scaler
pad = np.zeros((len(preds_scaled), X.shape[-1]))
pad[:,0] = preds_scaled
inv = scaler.inverse_transform(pad)[:,0]
dates = pd.date_range(df.index[-1]+pd.Timedelta(days=1), periods=30, freq='B')
lstm_price_fc = pd.Series(inv, index=dates)