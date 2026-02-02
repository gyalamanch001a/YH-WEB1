import importlib, os
m = importlib.import_module('server')
print('server module file:', m.__file__)
print('cwd:', os.getcwd())
