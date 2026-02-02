import asyncio
from agent.event_bus import EventBus
from data_fetcher import DataFetcher
from feature_pipeline import FeaturePipeline
from agent.signal_processor import SignalProcessor
from agent.agent_core import TradingAgent

async def run():
    bus = EventBus()
    fetcher = DataFetcher(bus)
    features = FeaturePipeline(bus)
    signals = SignalProcessor(bus)
    agent = TradingAgent(bus, [fetcher, features, signals])
    await agent.start()

if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
