import json

with open("trash.txt", "r", encoding="utf-8") as f:
    data = f.read()

data = data.split("var initialState = JSON.parse('")[-1].split("');")[0]
data = json.loads(data)["data"]["entity"]["profile"]

with open("data.csv", "w", encoding="utf-8") as f:
    for d in data:
        url = f"https://2gis.by/minsk/firm/{d}/"
        add = f"г. Минск, {data[d]['data']['address_name']}"
        res = f"{add};{url};\n"
        print(res)
        f.write(res)
