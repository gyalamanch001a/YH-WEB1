from __future__ import annotations
import threading, queue, time
import tkinter as tk
from tkinter import ttk, messagebox
import pandas as pd
import yfinance as yf

# Use relative imports so the package can be executed via `python -m stock_gui_app.app.ui.main_app`
from ..util.logging_config import init_logger
from ..services.tickers import load_tickers, add_ticker, remove_ticker
from ..indicators.core import enrich
from ..models.trainer import train_high_low
from .plotting import build_price_figure, PlotBuildError

init_logger()

class AppState:
    def __init__(self):
        self.models = {}  # ticker -> models
        self.data_cache: dict[str, pd.DataFrame] = {}
        self.training = False

state = AppState()

class Worker:
    def __init__(self):
        self.q = queue.Queue()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def submit(self, fn, *a, **k):
        self.q.put((fn, a, k))

    def loop(self):
        while True:
            fn, a, k = self.q.get()
            try:
                fn(*a, **k)
            except Exception as e:
                print("Worker error", e)

worker = Worker()

class MainGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Stock Predictor")
        self.geometry("1000x620")
        self._build_layout()
        self.refresh_tickers()

    def _build_layout(self):
        root = ttk.Frame(self)
        root.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(root, width=200)
        left.pack(side=tk.LEFT, fill=tk.Y)
        right = ttk.Frame(root)
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # Ticker Treeview
        self.tree = ttk.Treeview(left, columns=("Ticker","Last Close","Pred High","Pred Low"), show="headings", height=18)
        for col, w in [("Ticker",80),("Last Close",90),("Pred High",90),("Pred Low",90)]:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w, anchor="center")
        self.tree.pack(fill=tk.BOTH, expand=True, pady=4)

        # Controls
        ctl = ttk.Frame(left)
        ctl.pack(fill=tk.X, pady=4)
        self.sym_var = tk.StringVar()
        tk.Entry(ctl, textvariable=self.sym_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(ctl, text="Add", command=self.add_ticker).pack(side=tk.LEFT, padx=2)
        ttk.Button(ctl, text="Remove", command=self.remove_ticker).pack(side=tk.LEFT)
        ttk.Button(ctl, text="Train", command=self.train_all).pack(side=tk.LEFT, padx=2)
        ttk.Button(ctl, text="Plot", command=self.plot_selected).pack(side=tk.LEFT)

        # Indicator selection
        ind_frame = ttk.LabelFrame(left, text="Indicators")
        ind_frame.pack(fill=tk.X, pady=4)
        self.ind_vars = {k: tk.BooleanVar(value=(k in ("SMA20","EMA20"))) for k in ["SMA20","EMA20","RSI14","BOLL","MACD"]}
        for k,v in self.ind_vars.items():
            ttk.Checkbutton(ind_frame, text=k, variable=v).pack(anchor="w")

        # Progress bar
        self.progress = ttk.Progressbar(left, mode="indeterminate")

        # Right side canvas placeholder (lazy create)
        self.plot_container = ttk.Frame(right)
        self.plot_container.pack(fill=tk.BOTH, expand=True)

    def refresh_tickers(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        df = load_tickers()
        for _, r in df.iterrows():
            self.tree.insert("", "end", values=(r.ticker, "-","-","-"))

    def add_ticker(self):
        sym = self.sym_var.get().strip().upper()
        if not sym:
            return
        if add_ticker(sym):
            self.refresh_tickers()
        else:
            messagebox.showinfo("Info", f"Ticker {sym} already present or invalid")

    def remove_ticker(self):
        sel = self.tree.selection()
        if not sel:
            return
        sym = self.tree.item(sel[0])["values"][0]
        if remove_ticker(sym):
            self.refresh_tickers()

    def train_all(self):
        if state.training:
            return
        state.training = True
        self.progress.pack(fill=tk.X, pady=4)
        self.progress.start(12)
        worker.submit(self._train_worker)

    def _train_worker(self):
        import logging
        log = logging.getLogger("train")
        df_tickers = load_tickers()
        for _, r in df_tickers.iterrows():
            sym = r.ticker
            try:
                raw = yf.download(sym, period="6mo", interval="1d", progress=False)
                if raw.empty:
                    continue
                inds = [k for k,v in self.ind_vars.items() if v.get()]
                enriched = enrich(raw.rename(columns=str.title), inds)
                state.data_cache[sym] = enriched
                models = train_high_low(enriched)
                if models:
                    state.models[sym] = models
                    last_close = float(enriched["Close"].iloc[-1])
                    # Single row prediction
                    row = enriched.tail(1)
                    ph, pl = models.predict(row)
                    self.after(0, lambda s=sym, lc=last_close, ph=ph, pl=pl: self.update_row(s, lc, ph, pl))
            except Exception as e:
                log.exception("Training failed for %s", sym)
        self.after(0, self._train_done)

    def _train_done(self):
        self.progress.stop()
        self.progress.pack_forget()
        state.training = False

    def update_row(self, sym, last_close, ph, pl):
        for iid in self.tree.get_children():
            vals = self.tree.item(iid)["values"]
            if vals[0] == sym:
                self.tree.item(iid, values=(sym, f"{last_close:.2f}", f"{ph:.2f}", f"{pl:.2f}"))
                return

    def plot_selected(self):
        sel = self.tree.selection()
        if not sel: return
        sym = self.tree.item(sel[0])["values"][0]
        df = state.data_cache.get(sym)
        if df is None:
            messagebox.showwarning("No Data", "Train or fetch data first.")
            return
        inds = [k for k,v in self.ind_vars.items() if v.get()]
        fig = build_price_figure(df, inds)
        # embed
        for child in self.plot_container.winfo_children():
            child.destroy()
        import matplotlib
        matplotlib.use("TkAgg")
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        canvas = FigureCanvasTkAgg(fig, master=self.plot_container)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        import matplotlib.pyplot as plt
        plt.close(fig)

if __name__ == "__main__":
    app = MainGUI()
    app.mainloop()
