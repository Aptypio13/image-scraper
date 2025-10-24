# Image Scraping Service

A web scraper that extracts artwork images and metadata from art gallery websites, with AI-powered metadata extraction and duplicate handling.

## How It Works

### Static vs JavaScript-Rendered Sites

**Static Sites**: Uses `aiohttp` with `BeautifulSoup` for fast HTML parsing.

**JavaScript-Rendered Sites**: Uses `Playwright` to render JavaScript content, with specific handling for:
- Nuxt.js/Vue.js sites (like 56henry.nyc)
- React-based galleries
- Single-page applications

**Detection Logic**: Automatically detects JS-heavy sites and switches to Playwright when needed.

### AI-Powered Metadata Extraction

Uses OpenAI GPT-3.5-turbo to convert messy HTML text into structured artwork metadata.

**Exact Prompt Used**:
```
You are an art metadata expert. Extract artwork information from this text and return ONLY a JSON object with these exact fields:
{
  "title": "artwork title (not exhibition name)",
  "artist": "artist name", 
  "material": "medium/material",
  "year": year,
  "width": width_in_inches,
  "height": height_in_inches,
  "confidence": 0.0-1.0
}

RULES:
- Title must be artwork title, NOT exhibition/gallery names
- Artist must be actual artist name, not generic terms
- Material must be specific (e.g., "oil on canvas"), not generic ("canvas")
- Extract dimensions in inches
- Return confidence score based on data quality

Text to analyze: {context_text}
```

**Post-Processing**: Validates AI output and filters out invalid data using pattern matching.

### Duplicate Handling

**Two-Level Deduplication**:
1. **URL-based**: Same image URL = same artwork
2. **Content-based**: SHA-1 hash of image data prevents identical images

**Persistent Storage**: Saves processed hashes to `institutions/processed_hashes.json` to prevent duplicates across scraping sessions.

### Assumptions & Limitations

**Assumptions**:
- Art galleries follow common URL patterns (`/exhibitions/`, `/artists/`, `/collection/`)
- Images larger than 150x150 pixels are likely artworks
- Alt text and surrounding HTML contain artwork metadata

**Limitations**:
- Requires OpenAI API key for metadata extraction
- May miss images loaded via complex JavaScript interactions
- Some sites may block automated requests
- Metadata quality depends on website structure

## Installation

```bash
pip install -r requirements.txt
playwright install chromium  # For JS sites
export OPENAI_API_KEY=your_key_here  # For AI extraction
```

## Usage

```bash
# Single site
python main.py https://example-gallery.com

# Interactive mode
python main.py interactive

# Batch mode
python main.py batch https://site1.com https://site2.com
```

## Output

Images saved to `institutions/[Gallery Name]/` with metadata in `metadata.json`:

```json
[
  {
    "image_id": "abc123...",
    "artist": "John Smith",
    "title": "Untitled #5",
    "material": "oil on canvas",
    "width": 24.0,
    "height": 36.0,
    "year": 2023,
    "image_url": "https://...",
    "source_url": "https://...",
    "artist_confidence": 0.9,
    "work_confidence": 0.8
  }
]
```