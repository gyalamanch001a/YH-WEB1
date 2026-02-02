import asyncio, time
from backend.server import app, lifespan

async def main():
    print('Entering lifespan context...')
    async with lifespan(app):
        print('Inside lifespan context, sleeping 5s...')
        await asyncio.sleep(5)
        print('Exiting inner block (will now leave context)')
    print('Lifespan context exited.')

if __name__ == '__main__':
    asyncio.run(main())