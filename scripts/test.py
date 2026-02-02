import requests

url = 'https://data.unwrangle.com/api/getter/?platform=overstock_detail&url=https%3A%2F%2Fwww.overstock.com%2Fproducts%2Fcaistor-coastal-coral-reef-pattern-tropical-area-rug-30831454&api_key=API_KEY'
response = requests.get(url)
print(response.json())