import requests

token = open('.env').read().split('NOTION_TOKEN=')[1].split('\n')[0].strip()
headers = {
    'Authorization': f'Bearer {token}',
    'Notion-Version': '2026-03-11'
}
r = requests.post('https://api.notion.com/v1/search', headers=headers, json={
    'filter': {'value': 'database', 'property': 'object'},
    'page_size': 100
})
data = r.json()

print('DATABASES FOUND:')
print('=' * 50)
for db in data.get('results', []):
    title_parts = []
    for t in db.get('title', []):
        title_parts.append(t.get('plain_text', ''))
    title = ''.join(title_parts) or 'Untitled'
    db_id = db['id']
    print(f'Title: {title}')
    print(f'ID:    {db_id}')
    print()