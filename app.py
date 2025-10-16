from flask import Flask, request, jsonify, render_template
import asyncio
import threading
from scraper import scrape_multiple_queries  

app = Flask(__name__)

async def run_async_scraper(queries, pages_per_query=10, headless=True):
    await scrape_multiple_queries(queries, pages_per_query, headless)

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/search', methods=['POST'])
def search():
    query = request.form.get('query') or request.json.get('query')
    pages = int(request.form.get('pages', 10)) if request.form else int(request.json.get('pages', 10))
    headless = request.form.get('headless', 'true').lower() == 'true' if request.form else request.json.get('headless', True)
    
    if not query:
        return jsonify({"error": "Query is required"}), 400
    asyncio.run(run_async_scraper([query], pages, headless))
    return jsonify({"message": "Search started."})

if __name__ == '__main__':
    app.run(debug=True)