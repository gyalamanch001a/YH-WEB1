import uvicorn, time
print('PROGRAMMATIC START...')
uvicorn.run('backend.server:app', host='127.0.0.1', port=8000, log_level='debug')
print('PROGRAMMATIC END (should not reach if server stays up)')
