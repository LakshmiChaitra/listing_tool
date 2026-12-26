"""Start ListingFinder: python server.py, or gunicorn server:app."""
import os

from listingfinder.server import app

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=int(os.getenv('LISTINGFINDER_PORT', '8765')))
