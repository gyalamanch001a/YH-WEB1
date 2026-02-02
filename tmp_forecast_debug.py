import asyncio
import json
from server import stock_forecast


tickers = ["QBTS", "MARA"]


async def main() -> None:
    for t in tickers:
        try:
            res = await stock_forecast({"ticker": t, "period": "1mo", "interval": "1d"})
            print("OK", t, json.dumps(res, default=str)[:600])
        except Exception as e:
            import traceback
            print("ERR", t, e)
            traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
