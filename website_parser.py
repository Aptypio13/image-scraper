"""
Website parser module for extracting text and links
"""
import asyncio
import logging
import aiohttp
import hashlib
import re
import json
import cloudscraper
from urllib.parse import urljoin, urlparse
from typing import List, Dict, Any, Set, Optional
from bs4 import BeautifulSoup
from config import config
from events import Event, EventType, WebsiteParseRequestEvent, ImageFoundEvent, WebsiteParsingCompleteEvent
from event_handler import event_handler
from site_parsers import site_parser_config, universal_extractor
from validation_utils import ValidationUtils
# Database removed - saving images to file system instead

# Playwright for JavaScript rendering
try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

logger = logging.getLogger(__name__)

class WebsiteParser:
    """Parses websites and extracts text content and links"""
    
    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
        self.visited_urls: Set[str] = set()
        self.running = False
        self.content_priorities = {
            'inventory': 3,      # Highest priority
            'collection': 3,     # Highest priority
            'artist': 3,         # Highest priority
            'exhibition': 2,     # High priority (current only)
            'current': 2,        # High priority
            'show': 2,           # High priority
            'generic': 1         # Lowest priority
        }
        self.parsing_queue: Set[str] = set()  # URLs currently being parsed
        
    async def start(self):
        """Start the website parser"""
        self.running = True
        
        # Create HTTP session with better headers
        timeout = aiohttp.ClientTimeout(total=config.scraping.request_timeout)
        headers = {
            'User-Agent': config.scraping.user_agents[0],
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate, br',
            'DNT': '1',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
        }
        # Configure connector with Brotli support
        connector = aiohttp.TCPConnector()
        
        self.session = aiohttp.ClientSession(
            timeout=timeout,
            headers=headers,
            connector=connector
        )
        
        # Subscribe to events
        event_handler.subscribe(EventType.WEBSITE_PARSE_REQUEST, self._handle_parse_request)
        
        logger.info("Website parser started")
        
    async def stop(self):
        """Stop the website parser"""
        self.running = False
        
        if self.session:
            await self.session.close()
            
        logger.info("Website parser stopped")
        
    async def _handle_parse_request(self, event: Event):
        """Handle website parse request event"""
        logger.debug(f"Received parse request event: {event}")
        url = event.data.get('url')
        if not url:
            logger.error("No URL in parse request")
            return
            
        # Check if we're already parsing this URL
        if url in self.parsing_queue:
            logger.debug(f"Already parsing {url}, skipping duplicate request")
            return
            
        try:
            logger.debug(f"Starting to parse website: {url}")
            await self.parse_website(url)
            logger.debug(f"Finished parsing website: {url}")
        except Exception as e:
            logger.error(f"Error parsing website {url}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            
    def _normalize_url(self, url: str) -> str:
        """Normalize URL by adding protocol if missing"""
        if not url:
            return url
            
        # If URL doesn't start with http:// or https://, add https://
        if not url.startswith(('http://', 'https://')):
            # Check if it looks like a domain name
            if '.' in url and not url.startswith('www.'):
                url = f"https://{url}"
            elif url.startswith('www.'):
                url = f"https://{url}"
            else:
                # If it doesn't look like a domain, assume it's a path and add https://
                url = f"https://{url}"
        
        return url

    async def parse_website(self, base_url: str):
        """Parse a website and all its linked pages"""
        # Normalize the URL first
        normalized_url = self._normalize_url(base_url)
        logger.info(f"Starting to parse website: {normalized_url} (original: {base_url})")
        
        # Clear visited URLs for new website parsing session
        self.visited_urls.clear()
        self.parsing_queue.clear()
        logger.info(f"Cleared visited URLs and parsing queue for new session. Starting fresh with {len(self.visited_urls)} visited URLs")
        logger.debug(f"About to start main page parsing for {normalized_url}")
        
        # Parse the main page (but don't mark as visited yet)
        try:
            main_page_result = await self._parse_page(normalized_url, is_main_page=True)
            logger.debug(f"Main page result: {main_page_result}")
            
            # Find and parse linked pages using the already parsed content
            logger.debug(f"About to call _discover_and_parse_pages with main_page_result: {main_page_result}")
            await self._discover_and_parse_pages(normalized_url, main_page_result)
            logger.debug(f"Finished _discover_and_parse_pages")
        except Exception as e:
            logger.error(f"Error in main page parsing or discovery: {e}")
            import traceback
            logger.error(traceback.format_exc())
        
        # Now mark the main page as visited
        self.visited_urls.add(normalized_url)
        
        # Count images found during parsing
        images_found = len(self.visited_urls)  # This is a rough estimate
        
        logger.info(f"Finished parsing website: {normalized_url}")
        
        # Publish completion event
        completion_event = WebsiteParsingCompleteEvent(
            url=normalized_url,
            pages_parsed=len(self.visited_urls),
            images_found=images_found,
            source_module="website_parser"
        )
        logger.debug(f"Publishing completion event: {completion_event}")
        await event_handler.publish(completion_event)
        logger.debug(f"Completion event published successfully")
        
    async def _parse_page(self, url: str, is_main_page: bool = False) -> Dict[str, Any]:
        """Parse a single page with loop prevention"""
        # Check if URL was already visited or is currently being parsed
        if url in self.visited_urls:
            logger.debug(f"Skipping already visited URL: {url}")
            return {}
            
        if url in self.parsing_queue:
            logger.debug(f"Skipping URL currently being parsed: {url}")
            return {}
            
        # Add to parsing queue to prevent concurrent parsing of same URL
        self.parsing_queue.add(url)
        
        try:
            logger.debug(f"Parsing page: {url}")
            
            # Fetch page content
            logger.debug(f"Fetching page content for {url}")
            content = await self._fetch_page(url)
            logger.debug(f"Fetched content length: {len(content) if content else 0}")
            if not content:
                logger.debug(f"No content fetched for {url}")
                return {}
                
            # Parse HTML
            soup = BeautifulSoup(content, 'html.parser')
            
            # Extract page information
            title = soup.find('title')
            title_text = title.get_text().strip() if title else None
            
            # Extract text content
            text_content = self._extract_text_content(soup)
            
            # Extract images
            images = self._extract_images(soup, url)
            
            # Extract links
            links = self._extract_links(soup, url)
            
            # Publish image found events
            for img_data in images:
                event = ImageFoundEvent(
                    img_data['url'],
                    url,
                    img_data['metadata'],
                    'website_parser'
                )
                await event_handler.publish(event)
                
            logger.debug(f"Parsed page {url}: {len(images)} images, {len(links)} links")
            
            # Mark as visited only after successful parsing (unless it's the main page)
            if not is_main_page:
                self.visited_urls.add(url)
            
            return {
                'url': url,
                'title': title_text,
                'content': text_content,
                'html_content': content,  # Store raw HTML content for page discovery
                'images': images,
                'links': links
            }
            
        except Exception as e:
            logger.error(f"Error parsing page {url}: {e}")
            return {}
        finally:
            # Remove from parsing queue
            self.parsing_queue.discard(url)
            
    async def _fetch_page(self, url: str) -> Optional[str]:
        """Fetch page content with retry logic for 403 errors and cloudscraper fallback - Universal for different site types"""
        import random
        logger.debug(f"Starting to fetch page: {url}")
        
        # Determine site type for specialized handling
        site_type = site_parser_config.get_site_type(url)
        logger.debug(f"Detected site type: {site_type}")
        
        # For JavaScript-heavy sites, try Playwright first
        js_heavy_sites = ['guggenheim', 'moma', 'metmuseum', 'tate', 'louvre', 'prado', 'artbasel', 'frieze', '56henry', 'nuxt', 'vue']
        if any(js_site in url.lower() for js_site in js_heavy_sites):
            logger.info(f"Trying Playwright first for JavaScript-heavy site: {url}")
            playwright_result = await self._fetch_page_with_playwright(url)
            if playwright_result:
                return playwright_result
        
        for attempt in range(config.scraping.max_retries):
            try:
                logger.debug(f"Attempt {attempt + 1} to fetch {url}")
                # Rotate user agent on retry
                if attempt > 0:
                    user_agent = random.choice(config.scraping.user_agents)
                    headers = {
                        'User-Agent': user_agent,
                        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                        'Accept-Language': 'en-US,en;q=0.5',
                        'Accept-Encoding': 'gzip, deflate, br',
                        'DNT': '1',
                        'Connection': 'keep-alive',
                        'Upgrade-Insecure-Requests': '1',
                    }
                    # Create a new session with different headers for retry
                    timeout = aiohttp.ClientTimeout(total=config.scraping.request_timeout)
                    connector = aiohttp.TCPConnector()
                    async with aiohttp.ClientSession(timeout=timeout, headers=headers, connector=connector) as retry_session:
                        async with retry_session.get(url) as response:
                            if response.status == 200:
                                return await response.text()
                            elif response.status == 403 and attempt < config.scraping.max_retries - 1:
                                logger.warning(f"HTTP 403 for {url}, retrying with different user agent (attempt {attempt + 1})")
                                await asyncio.sleep(config.scraping.request_delay * (attempt + 1))
                                continue
                            else:
                                logger.warning(f"HTTP {response.status} for {url}")
                                # Don't return None here, let it continue to cloudscraper fallback
                                break
                else:
                    # First attempt with existing session
                    if not self.session or self.session.closed:
                        logger.error(f"Session is None or closed for first attempt at {url}")
                        break
                    logger.debug(f"Using existing session to fetch {url}")
                    async with self.session.get(url) as response:
                        if response.status == 200:
                            return await response.text()
                        elif response.status == 403 and attempt < config.scraping.max_retries - 1:
                            logger.warning(f"HTTP 403 for {url}, retrying with different user agent (attempt {attempt + 1})")
                            await asyncio.sleep(config.scraping.request_delay * (attempt + 1))
                            continue
                        else:
                            logger.warning(f"HTTP {response.status} for {url}")
                            # Don't return None here, let it continue to cloudscraper fallback
                            break
                            
            except Exception as e:
                logger.debug(f"Exception in fetch attempt {attempt + 1} for {url}: {type(e).__name__}: {e}")
                import traceback
                logger.debug(f"Traceback: {traceback.format_exc()}")
                if attempt < config.scraping.max_retries - 1:
                    logger.warning(f"Error fetching {url} (attempt {attempt + 1}): {e}, retrying...")
                    await asyncio.sleep(config.scraping.request_delay * (attempt + 1))
                else:
                    logger.error(f"Error fetching {url} after {config.scraping.max_retries} attempts: {e}")
                    return None
        
        # If all aiohttp attempts failed, try cloudscraper as fallback
        logger.info(f"Trying cloudscraper fallback for {url}")
        cloudscraper_result = self._fetch_page_with_cloudscraper(url)
        
        # For JavaScript-heavy sites, try Playwright even if cloudscraper worked
        if any(js_site in url.lower() for js_site in ['guggenheim', 'moma', 'metmuseum', 'tate', 'louvre']):
            logger.info(f"Trying Playwright for JavaScript-heavy site: {url}")
            playwright_result = await self._fetch_page_with_playwright(url)
            if playwright_result:
                return playwright_result
        
        # If cloudscraper worked and it's not a JS-heavy site, return cloudscraper result
        if cloudscraper_result:
            return cloudscraper_result
        
        # Final fallback: try with different headers and approaches
        logger.info(f"Trying final fallback approach for {url}")
        fallback_result = await self._fetch_page_fallback(url)
        if fallback_result:
            return fallback_result
            
        return None
    
    async def _fetch_page_fallback(self, url: str) -> Optional[str]:
        """Final fallback method for difficult sites"""
        try:
            # Try with different user agents and headers
            fallback_headers = [
                {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate, br',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                    'Upgrade-Insecure-Requests': '1',
                    'Sec-Fetch-Dest': 'document',
                    'Sec-Fetch-Mode': 'navigate',
                    'Sec-Fetch-Site': 'none',
                    'Cache-Control': 'max-age=0'
                },
                {
                    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate, br',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                    'Upgrade-Insecure-Requests': '1'
                },
                {
                    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.5',
                    'Accept-Encoding': 'gzip, deflate, br',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                    'Upgrade-Insecure-Requests': '1'
                }
            ]
            
            for i, headers in enumerate(fallback_headers):
                try:
                    timeout = aiohttp.ClientTimeout(total=config.scraping.request_timeout)
                    connector = aiohttp.TCPConnector()
                    
                    async with aiohttp.ClientSession(timeout=timeout, headers=headers, connector=connector) as session:
                        async with session.get(url) as response:
                            if response.status == 200:
                                content = await response.text()
                                logger.info(f"Fallback method {i+1} succeeded for {url}")
                                return content
                            else:
                                logger.debug(f"Fallback method {i+1} returned status {response.status} for {url}")
                                
                except Exception as e:
                    logger.debug(f"Fallback method {i+1} failed for {url}: {e}")
                    continue
            
            logger.error(f"All fallback methods failed for {url}")
            return None
            
        except Exception as e:
            logger.error(f"Fallback method error for {url}: {e}")
            return None

    def _fetch_page_with_cloudscraper(self, url: str) -> Optional[str]:
        """Fallback method using cloudscraper for Cloudflare protection"""
        try:
            import random
            
            # Try different browser configurations
            browser_configs = [
                {'browser': 'chrome', 'platform': 'windows', 'mobile': False},
                {'browser': 'firefox', 'platform': 'windows', 'mobile': False},
                {'browser': 'safari', 'platform': 'darwin', 'mobile': False},
            ]
            
            for config_idx, browser_config in enumerate(browser_configs):
                try:
                    # Create cloudscraper session
                    scraper = cloudscraper.create_scraper(browser=browser_config)
                    
                    # Set random user agent
                    user_agent = random.choice(config.scraping.user_agents)
                    scraper.headers.update({
                        'User-Agent': user_agent,
                        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                        'Accept-Language': 'en-US,en;q=0.5',
                        'Accept-Encoding': 'gzip, deflate, br',
                        'DNT': '1',
                        'Connection': 'keep-alive',
                        'Upgrade-Insecure-Requests': '1',
                    })
                    
                    logger.info(f"Trying cloudscraper with {browser_config['browser']} for {url}")
                    response = scraper.get(url, timeout=config.scraping.request_timeout)
                    
                    if response.status_code == 200:
                        logger.info(f"Successfully fetched {url} using cloudscraper with {browser_config['browser']}")
                        return response.text
                    else:
                        logger.warning(f"Cloudscraper HTTP {response.status_code} for {url} with {browser_config['browser']}")
                        
                except Exception as e:
                    logger.warning(f"Cloudscraper error with {browser_config['browser']} for {url}: {e}")
                    continue
            
            logger.error(f"All cloudscraper attempts failed for {url}")
            return None
                
        except Exception as e:
            logger.error(f"Cloudscraper setup error for {url}: {e}")
            return None

    async def _fetch_page_with_playwright(self, url: str) -> Optional[str]:
        """Fetch page content using Playwright for JavaScript rendering"""
        if not PLAYWRIGHT_AVAILABLE:
            logger.warning("Playwright not available, skipping JavaScript rendering")
            return None
            
        try:
            async with async_playwright() as p:
                # Launch browser
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(
                    user_agent=config.scraping.user_agents[0],
                    viewport={'width': 1920, 'height': 1080}
                )
                page = await context.new_page()
                
                # Navigate to page
                logger.info(f"Loading {url} with Playwright...")
                await page.goto(url, wait_until='networkidle', timeout=30000)
                
                # Handle cookie consent if present
                try:
                    # Look for common cookie consent buttons
                    cookie_selectors = [
                        'button:has-text("I Accept")',
                        'button:has-text("Accept")',
                        'button:has-text("Accept All")',
                        'button:has-text("Accept Cookies")',
                        '[data-testid*="accept"]',
                        '[id*="accept"]',
                        '.cookie-accept',
                        '.accept-cookies'
                    ]
                    
                    for selector in cookie_selectors:
                        try:
                            if await page.locator(selector).count() > 0:
                                logger.info(f"Found cookie consent button: {selector}")
                                await page.click(selector)
                                await page.wait_for_timeout(2000)  # Wait for page to update
                                break
                        except:
                            continue
                            
                except Exception as e:
                    logger.debug(f"Cookie consent handling: {e}")
                
                # Wait for content to load - longer wait for JavaScript-heavy sites
                await page.wait_for_timeout(5000)
                
                # For Nuxt.js/Vue.js sites, wait for specific elements
                if 'nuxt' in url.lower() or 'vue' in url.lower() or '56henry' in url.lower():
                    try:
                        # Wait for the main content to be rendered
                        await page.wait_for_selector('main, .main_container, #home', timeout=10000)
                        logger.info("Main content loaded for Nuxt.js site")
                    except:
                        logger.debug("Main content selector not found, continuing...")
                
                # Try to wait for images to load
                try:
                    await page.wait_for_selector('img', timeout=10000)
                    # Additional wait for images to fully load
                    await page.wait_for_timeout(2000)
                except:
                    pass
                
                # For gallery sites, try to trigger any lazy loading
                try:
                    # Scroll down to trigger lazy loading
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(2000)
                    await page.evaluate("window.scrollTo(0, 0)")
                    await page.wait_for_timeout(1000)
                except:
                    pass
                
                # Get page content
                content = await page.content()
                await browser.close()
                
                logger.info(f"Successfully loaded {url} with Playwright ({len(content)} chars)")
                return content
                
        except Exception as e:
            logger.error(f"Playwright error fetching {url}: {e}")
            return None
            
    def _extract_text_content(self, soup: BeautifulSoup) -> str:
        """Extract text content from page"""
        # Remove script and style elements
        for script in soup(["script", "style"]):
            script.decompose()
            
        # Get text
        text = soup.get_text()
        
        # Clean up whitespace
        lines = (line.strip() for line in text.splitlines())
        chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
        text = ' '.join(chunk for chunk in chunks if chunk)
        
        return text
        
    def _extract_images(self, soup: BeautifulSoup, base_url: str) -> List[Dict[str, Any]]:
        """Extract images from page - Universal for different art site types"""
        images = []
        
        # Extract from standard img tags
        for img in soup.find_all('img'):
            img_data = self._process_image_tag(img, base_url)
            if img_data:
                images.append(img_data)
        
        # Extract from picture elements (responsive images)
        for picture in soup.find_all('picture'):
            for source in picture.find_all('source'):
                img_data = self._process_source_tag(source, base_url)
                if img_data:
                    images.append(img_data)
        
        # Extract from background images in CSS
        for element in soup.find_all(style=True):
            bg_images = self._extract_background_images(element, base_url)
            images.extend(bg_images)
        
        # Extract from data attributes (common in modern galleries)
        for element in soup.find_all(attrs={'data-src': True}):
            img_data = self._process_data_src_element(element, base_url)
            if img_data:
                images.append(img_data)
        
        # Extract from lazy loading attributes
        for element in soup.find_all(attrs={'data-lazy': True}):
            img_data = self._process_lazy_element(element, base_url)
            if img_data:
                images.append(img_data)
        
        # Extract from gallery-specific containers
        gallery_containers = soup.find_all(['div', 'section'], class_=lambda x: x and any(
            keyword in ' '.join(x).lower() for keyword in 
            ['gallery', 'carousel', 'slider', 'grid', 'portfolio', 'works', 'artwork', 'image']
        ))
        
        for container in gallery_containers:
            container_images = self._extract_images_from_container(container, base_url)
            images.extend(container_images)
        
        return images
        
    def _process_image_tag(self, img_tag, base_url: str) -> Optional[Dict[str, Any]]:
        """Process a single img tag, filtering out generic gallery images - Universal for different site types"""
        # Get image URL - check multiple sources including srcset
        img_url = img_tag.get('src') or img_tag.get('data-src')
        
        # If no src, try to extract from srcset
        if not img_url:
            srcset = img_tag.get('srcset')
            if srcset:
                # Extract the highest resolution image from srcset
                # Format: "url1 1x, url2 2x" or "url1 900w, url2 1400w"
                srcset_parts = srcset.split(',')
                if srcset_parts:
                    # Get the last (highest resolution) image
                    last_part = srcset_parts[-1].strip()
                    # Extract URL (everything before the space)
                    img_url = last_part.split()[0]
        
        if not img_url:
            return None
            
        # Make URL absolute
        img_url = urljoin(base_url, img_url)
        
        # Use universal artwork detection
        if not universal_extractor.is_artwork_image(img_tag, base_url):
            return None
        
        # Extract metadata
        metadata = {
            'alt_text': img_tag.get('alt', ''),
            'title': img_tag.get('title', ''),
            'width': img_tag.get('width'),
            'height': img_tag.get('height'),
            'class': img_tag.get('class', []),
            'filename': img_url.split('/')[-1].split('?')[0]
        }
        
        # Extract contextual metadata from surrounding HTML
        contextual_metadata = self._extract_contextual_metadata(img_tag)
        metadata.update(contextual_metadata)
        
        # Extract metadata using universal extractor
        universal_metadata = universal_extractor.extract_metadata_from_element(img_tag.parent, base_url)
        metadata.update(universal_metadata)
        
        # Clean up metadata and validate image size
        try:
            width = int(metadata['width']) if metadata['width'] else 0
            height = int(metadata['height']) if metadata['height'] else 0
            
            # Skip very small images
            if not ValidationUtils.is_valid_image_size(width, height):
                return None
                
            metadata['width'] = width
            metadata['height'] = height
        except (ValueError, TypeError):
            metadata['width'] = None
            metadata['height'] = None
                
        return {
            'url': img_url,
            'metadata': metadata
        }
    
    def _process_source_tag(self, source_tag, base_url: str) -> Optional[Dict[str, Any]]:
        """Process a source tag from picture element"""
        img_url = source_tag.get('srcset') or source_tag.get('data-srcset')
        if not img_url:
            return None
        
        # Extract the first URL from srcset (format: "url1 1x, url2 2x")
        first_url = img_url.split(',')[0].split()[0]
        img_url = urljoin(base_url, first_url)
        
        # Filter out generic images
        if self._is_generic_gallery_image(source_tag, img_url):
            return None
        
        metadata = {
            'alt_text': source_tag.get('alt', ''),
            'title': source_tag.get('title', ''),
            'class': source_tag.get('class', []),
            'filename': img_url.split('/')[-1].split('?')[0]
        }
        
        return {
            'url': img_url,
            'metadata': metadata
        }
    
    def _extract_background_images(self, element, base_url: str) -> List[Dict[str, Any]]:
        """Extract background images from CSS style attributes"""
        images = []
        style = element.get('style', '')
        
        # Look for background-image URLs
        bg_pattern = r'background-image:\s*url\(["\']?([^"\')\s]+)["\']?\)'
        matches = re.findall(bg_pattern, style, re.IGNORECASE)
        
        for match in matches:
            img_url = urljoin(base_url, match)
            
            # Filter out generic images
            if not self._is_generic_gallery_image(element, img_url):
                metadata = {
                    'alt_text': '',
                    'title': '',
                    'class': element.get('class', []),
                    'filename': img_url.split('/')[-1].split('?')[0],
                    'source': 'background-image'
                }
                
                images.append({
                    'url': img_url,
                    'metadata': metadata
                })
        
        return images
    
    def _process_data_src_element(self, element, base_url: str) -> Optional[Dict[str, Any]]:
        """Process element with data-src attribute"""
        img_url = element.get('data-src')
        if not img_url:
            return None
        
        img_url = urljoin(base_url, img_url)
        
        if self._is_generic_gallery_image(element, img_url):
            return None
        
        metadata = {
            'alt_text': element.get('alt', ''),
            'title': element.get('title', ''),
            'class': element.get('class', []),
            'filename': img_url.split('/')[-1].split('?')[0],
            'source': 'data-src'
        }
        
        return {
            'url': img_url,
            'metadata': metadata
        }
    
    def _process_lazy_element(self, element, base_url: str) -> Optional[Dict[str, Any]]:
        """Process element with data-lazy attribute"""
        img_url = element.get('data-lazy')
        if not img_url:
            return None
        
        img_url = urljoin(base_url, img_url)
        
        if self._is_generic_gallery_image(element, img_url):
            return None
        
        metadata = {
            'alt_text': element.get('alt', ''),
            'title': element.get('title', ''),
            'class': element.get('class', []),
            'filename': img_url.split('/')[-1].split('?')[0],
            'source': 'data-lazy'
        }
        
        return {
            'url': img_url,
            'metadata': metadata
        }
    
    def _extract_images_from_container(self, container, base_url: str) -> List[Dict[str, Any]]:
        """Extract images from gallery-specific containers"""
        images = []
        
        # Look for images within the container
        for img in container.find_all('img'):
            img_data = self._process_image_tag(img, base_url)
            if img_data:
                images.append(img_data)
        
        # Look for background images in the container
        for element in container.find_all(style=True):
            bg_images = self._extract_background_images(element, base_url)
            images.extend(bg_images)
        
        return images
        
    def _extract_contextual_metadata(self, img_tag) -> Dict[str, Any]:
        """Extract contextual metadata from HTML around the image - Universal for different site types"""
        contextual_metadata = {
            'artwork_title': '',
            'artwork_artist': '',
            'artwork_material': '',
            'artwork_dimensions': '',
            'artwork_year': '',
            'context_text': '',
            'surrounding_text': ''
        }
        
        try:
            # Look for artwork information in nearby elements
            current = img_tag.parent
            search_depth = 0
            max_depth = 6  # Increased depth for better coverage
            
            # Collect all surrounding text for AI analysis
            surrounding_text_parts = []
            
            while current and search_depth < max_depth:
                # Look for text content in the current element - preserve HTML for better parsing
                text_content = current.get_text(strip=True)
                html_content = str(current)  # Keep HTML for italic/emphasis detection
                if text_content and len(text_content) > 3:
                    surrounding_text_parts.append(text_content)
                
                # Special handling for h2 tags with em content FIRST (highest priority)
                if not contextual_metadata.get('artwork_title'):
                    elements_to_check = [current]
                    if current.parent:
                        elements_to_check.append(current.parent)
                    
                    for element in elements_to_check:
                        h2_tags = element.find_all('h2')
                        for h2 in h2_tags:
                            em_tag = h2.find('em')
                            if em_tag:
                                title = em_tag.get_text(strip=True)
                                if (len(title) > 2 and len(title) < 100 and 
                                    not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard']) and
                                    not re.search(r'\d{4}', title)):
                                    contextual_metadata['artwork_title'] = title
                                    break
                        if contextual_metadata.get('artwork_title'):
                            break
                
                # Look for artwork patterns in both text and HTML
                artwork_info = self._parse_artwork_text(text_content)
                if not artwork_info.get('artwork_title'):
                    # Try parsing HTML content for italicized titles
                    html_artwork_info = self._parse_artwork_text(html_content)
                    if html_artwork_info.get('artwork_title'):
                        artwork_info.update(html_artwork_info)
                
                if artwork_info:
                    # Only update if we don't already have a title from h2/em
                    if not contextual_metadata.get('artwork_title'):
                        contextual_metadata.update(artwork_info)
                
                # Check siblings for artwork information
                for sibling in current.find_all(['p', 'div', 'span', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'figcaption', 'caption']):
                    sibling_text = sibling.get_text(strip=True)
                    sibling_html = str(sibling)  # Keep HTML for italic/emphasis detection
                    if sibling_text and len(sibling_text) > 5:
                        surrounding_text_parts.append(sibling_text)
                        artwork_info = self._parse_artwork_text(sibling_text)
                        if not artwork_info.get('artwork_title'):
                            # Try parsing HTML content for italicized titles
                            html_artwork_info = self._parse_artwork_text(sibling_html)
                            if html_artwork_info.get('artwork_title'):
                                artwork_info.update(html_artwork_info)
                        if artwork_info:
                            contextual_metadata.update(artwork_info)
                
                
                # Check for specific artwork metadata attributes
                artwork_attrs = self._extract_artwork_attributes(current)
                if artwork_attrs:
                    contextual_metadata.update(artwork_attrs)
                
                # Check for structured data (JSON-LD, microdata)
                structured_data = self._extract_structured_data(current)
                if structured_data:
                    contextual_metadata.update(structured_data)
                
                if any(contextual_metadata.values()):
                    break
                    
                current = current.parent
                search_depth += 1
            
            # Combine all surrounding text for AI analysis
            if surrounding_text_parts:
                contextual_metadata['surrounding_text'] = ' | '.join(surrounding_text_parts[:5])  # Limit to first 5 parts
                
        except Exception as e:
            logger.debug(f"Error extracting contextual metadata: {e}")
            
        return contextual_metadata
    
    def _extract_artwork_attributes(self, element) -> Dict[str, Any]:
        """Extract artwork information from data attributes and classes"""
        artwork_info = {}
        
        # Check for common data attributes used by galleries
        data_attrs = {
            'data-title': 'artwork_title',
            'data-artist': 'artwork_artist',
            'data-medium': 'artwork_material',
            'data-dimensions': 'artwork_dimensions',
            'data-year': 'artwork_year',
            'data-medium': 'artwork_material',
            'data-material': 'artwork_material',
            'data-size': 'artwork_dimensions',
            'data-date': 'artwork_year'
        }
        
        for attr, key in data_attrs.items():
            value = element.get(attr)
            if value and value.strip():
                artwork_info[key] = value.strip()
        
        # Check CSS classes for artwork information
        class_list = ' '.join(element.get('class', [])).lower()
        
        # Look for artist names in classes (common pattern: "artist-john-smith")
        artist_match = re.search(r'artist-([a-z-]+)', class_list)
        if artist_match:
            artist_name = artist_match.group(1).replace('-', ' ').title()
            if not artwork_info.get('artwork_artist'):
                artwork_info['artwork_artist'] = artist_name
        
        # Look for years in classes (common pattern: "year-2023")
        year_match = re.search(r'year-(\d{4})', class_list)
        if year_match:
            year = int(year_match.group(1))
            if 1900 <= year <= 2030:
                artwork_info['artwork_year'] = year
        
        return artwork_info
    
    def _extract_structured_data(self, element) -> Dict[str, Any]:
        """Extract artwork information from structured data (JSON-LD, microdata)"""
        artwork_info = {}
        
        try:
            # Look for JSON-LD structured data
            json_scripts = element.find_all('script', type='application/ld+json')
            for script in json_scripts:
                try:
                    data = json.loads(script.string)
                    if isinstance(data, dict):
                        # Check for artwork-specific properties
                        if data.get('@type') in ['VisualArtwork', 'Painting', 'Sculpture', 'Photograph']:
                            if data.get('name'):
                                artwork_info['artwork_title'] = data['name']
                            if data.get('creator', {}).get('name'):
                                artwork_info['artwork_artist'] = data['creator']['name']
                            if data.get('artMedium'):
                                artwork_info['artwork_material'] = data['artMedium']
                            if data.get('artworkSurface'):
                                artwork_info['artwork_material'] = data['artworkSurface']
                            if data.get('width') and data.get('height'):
                                artwork_info['artwork_dimensions'] = f"{data['width']} x {data['height']}"
                            if data.get('dateCreated'):
                                artwork_info['artwork_year'] = data['dateCreated']
                except (json.JSONDecodeError, KeyError):
                    continue
            
            # Look for microdata
            for item in element.find_all(attrs={'itemtype': True}):
                itemtype = item.get('itemtype', '').lower()
                if 'visualartwork' in itemtype or 'painting' in itemtype or 'sculpture' in itemtype:
                    # Extract microdata properties
                    for prop in item.find_all(attrs={'itemprop': True}):
                        prop_name = prop.get('itemprop')
                        prop_value = prop.get_text(strip=True)
                        
                        if prop_name == 'name' and not artwork_info.get('artwork_title'):
                            artwork_info['artwork_title'] = prop_value
                        elif prop_name == 'creator' and not artwork_info.get('artwork_artist'):
                            artwork_info['artwork_artist'] = prop_value
                        elif prop_name == 'artMedium' and not artwork_info.get('artwork_material'):
                            artwork_info['artwork_material'] = prop_value
                        elif prop_name == 'width' and not artwork_info.get('artwork_dimensions'):
                            width = prop_value
                            height_elem = item.find(attrs={'itemprop': 'height'})
                            if height_elem:
                                height = height_elem.get_text(strip=True)
                                artwork_info['artwork_dimensions'] = f"{width} x {height}"
                        elif prop_name == 'dateCreated' and not artwork_info.get('artwork_year'):
                            try:
                                year = int(prop_value)
                                if 1900 <= year <= 2030:
                                    artwork_info['artwork_year'] = year
                            except ValueError:
                                pass
                                
        except Exception as e:
            logger.debug(f"Error extracting structured data: {e}")
        
        return artwork_info
        
    def _parse_artwork_text(self, text: str) -> Dict[str, Any]:
        """Parse artwork information from text content"""
        artwork_info = {}
        
        if not text or len(text) < 5:
            return artwork_info
            
        # Common patterns for artwork information
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        
        for i, line in enumerate(lines):
            line_lower = line.lower()
            
            # Look for artist patterns in concatenated text (like "On ViewOhad Meromi105 Henry Street...")
            if not artwork_info.get('artwork_artist'):
                # Look for artist name patterns in concatenated text
                # Try to find patterns like "Ohad Meromi" or "Mika Horibuchi" in the text
                artist_patterns = [
                    r'([A-Z][a-z]+ [A-Z][a-z]+)',  # First Last (with space)
                    r'([A-Z][a-z]+[A-Z][a-z]+)',  # FirstLast (concatenated)
                ]
                
                for pattern in artist_patterns:
                    matches = re.findall(pattern, line)
                    for match in matches:
                        # Clean up the match - add space between camelCase words if needed
                        if ' ' not in match:
                            artist_name = re.sub(r'([a-z])([A-Z])', r'\1 \2', match).strip()
                        else:
                            artist_name = match.strip()
                            
                        artist_name_lower = artist_name.lower()
                        
                        # Validate it's not exhibition info or other text
                        if (not any(skip in artist_name_lower for skip in ['on view', 'upcoming', 'exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'street', 'avenue', 'boulevard', 'henry', 'gansevoort', 'frieze', 'armory', 'london', 'basel', 'miami', 'paris', 'the armory', 'frieze london']) and
                            not re.search(r'\d{4}', artist_name) and  # Not a year
                            not re.search(r'(?:acrylic|oil|canvas|inches?|cm)', artist_name_lower) and  # Not material/dimensions
                            len(artist_name.split()) >= 2 and  # At least two words
                            len(artist_name) < 50 and  # Not too long
                            not re.search(r'\d', artist_name)):  # No numbers
                            artwork_info['artwork_artist'] = artist_name
                            break
                    if artwork_info.get('artwork_artist'):
                        break
            
            # Look for title patterns in concatenated text
            if not artwork_info.get('artwork_title'):
                # Try to extract title from concatenated text by looking for patterns
                # Skip exhibition info and extract potential artwork titles
                title_candidates = []
                
                # Split by common exhibition keywords to isolate potential titles
                parts = re.split(r'(?:on view|upcoming|exhibition|gallery|show|opening|closing|through|until|henry street|gansevoort street)', line_lower)
                
                for part in parts:
                    part = part.strip()
                    if (len(part) > 3 and len(part) < 100 and
                        not re.search(r'\d{4}', part) and  # Not a year
                        not re.search(r'\d+\s*(?:x|×)\s*\d+', part) and  # Not dimensions
                        not re.search(r'(?:acrylic|oil|canvas|inches?|cm)', part) and  # Not material/dimensions
                        not re.search(r'(?:street|avenue|boulevard|road)', part) and  # Not address
                        not re.search(r'(?:february|march|april|may|june|july|august|september|october|november|december)', part)):  # Not months
                        title_candidates.append(part)
                
                # Use the first valid candidate as title
                if title_candidates:
                    artwork_info['artwork_title'] = title_candidates[0]
            
            # Enhanced title extraction for exhibition content
            if not artwork_info.get('artwork_title'):
                # Look for italicized titles (common in exhibition descriptions)
                italic_patterns = [
                    r'<em>([^<]+)</em>',  # HTML italic tags
                    r'<i>([^<]+)</i>',    # HTML italic tags
                    r'_([^_]+)_',         # Markdown italic
                    r'\*([^*]+)\*',       # Markdown italic
                ]
                
                for pattern in italic_patterns:
                    matches = re.findall(pattern, line)
                    for match in matches:
                        title = match.strip()
                        # Validate it's a reasonable artwork title
                        if (len(title) > 2 and len(title) < 100 and 
                            not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard', 'figure', 'class', 'info_section', 'featured_image']) and
                            not re.search(r'\d{4}', title) and  # Not a year
                            not re.search(r'<[^>]+>', title)):  # Not HTML tags
                            artwork_info['artwork_title'] = title
                            break
                    if artwork_info.get('artwork_title'):
                        break
                
                # Look for titles in concatenated text patterns (like "ArtistNameTitle")
                if not artwork_info.get('artwork_title'):
                    # Pattern: ArtistName + Title (like "Ohad MeromiAt Rest")
                    artist_title_pattern = r'([A-Z][a-z]+ [A-Z][a-z]+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)'
                    match = re.search(artist_title_pattern, line)
                    if match:
                        artist_part = match.group(1)
                        title_part = match.group(2)
                        # Clean up the title part
                        title = re.sub(r'([a-z])([A-Z])', r'\1 \2', title_part).strip()
                        if (len(title) > 2 and len(title) < 100 and 
                            not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard']) and
                            not re.search(r'\d{4}', title)):
                            artwork_info['artwork_title'] = title
                
                # Look for specific 56henry.nyc patterns in HTML
                if not artwork_info.get('artwork_title'):
                    # Pattern: <h2>Artist<br>Address<br><em>Title</em><br>Address<br><time>Date</time></h2>
                    h2_em_pattern = r'<h2[^>]*>.*?<em>([^<]+)</em>.*?</h2>'
                    match = re.search(h2_em_pattern, line, re.DOTALL)
                    if match:
                        title = match.group(1).strip()
                        if (len(title) > 2 and len(title) < 100 and 
                            not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard']) and
                            not re.search(r'\d{4}', title)):
                            artwork_info['artwork_title'] = title
                
                # Look for quoted titles
                if not artwork_info.get('artwork_title'):
                    quote_patterns = [
                        r'"([^"]+)"',     # Double quotes
                        r"'([^']+)'",     # Single quotes
                    ]
                    
                    for pattern in quote_patterns:
                        matches = re.findall(pattern, line)
                        for match in matches:
                            title = match.strip()
                            if (len(title) > 2 and len(title) < 100 and 
                                not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard']) and
                                not re.search(r'\d{4}', title)):
                                artwork_info['artwork_title'] = title
                                break
                        if artwork_info.get('artwork_title'):
                            break
                
                # Look for titles after artist names (common pattern: "Artist Name, Title")
                if not artwork_info.get('artwork_title'):
                    title_after_artist = re.search(r'[A-Z][a-z]+ [A-Z][a-z]+,\s*([^,]+)', line)
                    if title_after_artist:
                        title = title_after_artist.group(1).strip()
                        if (len(title) > 2 and len(title) < 100 and 
                            not any(skip in title.lower() for skip in ['exhibition', 'gallery', 'show', 'opening', 'closing', 'through', 'until', 'henry', 'street', 'avenue', 'boulevard']) and
                            not re.search(r'\d{4}', title)):
                            artwork_info['artwork_title'] = title
                        
            # Look for material patterns
            if not artwork_info.get('artwork_material'):
                material_patterns = [
                    r'(acrylic gouache on canvas)',
                    r'(acrylic on canvas)',
                    r'(oil on canvas)',
                    r'(watercolor on paper)',
                    r'(charcoal on paper)',
                    r'(pencil on paper)',
                    r'(ink on paper)',
                    r'(acrylic on linen)',
                    r'(oil on linen)',
                    r'(mixed media)',
                    r'(photography)',
                    r'(digital print)',
                    r'(lithograph)',
                    r'(etching)',
                    r'(woodcut)',
                    r'(sculpture)',
                    r'(bronze)',
                    r'(marble)',
                    r'(ceramic)',
                    r'(glass)',
                    r'(fiber)',
                    r'(textile)',
                    r'(gouache)',
                    r'(tempera)',
                    r'(pastel)',
                    r'(collage)',
                    r'(assemblage)',
                    r'(installation)',
                    r'(video)',
                    r'(performance)',
                    r'(drawing)',
                    r'(painting)',
                    r'(print)',
                    r'(monotype)',
                    r'(screenprint)',
                    r'(serigraph)',
                    r'(wood)',
                    r'(metal)',
                    r'(plastic)',
                    r'(fabric)',
                    r'(paper)',
                    r'(canvas)',
                    r'(linen)',
                    r'(board)',
                    r'(panel)'
                ]
                
                for pattern in material_patterns:
                    match = re.search(pattern, line_lower)
                    if match:
                        artwork_info['artwork_material'] = match.group(1)
                        break
                        
            # Look for dimension patterns
            if not artwork_info.get('artwork_dimensions'):
                dimension_patterns = [
                    r'(\d+(?:\.\d+)?\s*(?:x|×)\s*\d+(?:\.\d+)?\s*(?:inches?|in|cm|centimeters?))',
                    r'(\d+(?:\.\d+)?\s*(?:x|×)\s*\d+(?:\.\d+)?\s*(?:\d+/\d+)?\s*(?:inches?|in))',
                    r'(\d+(?:\.\d+)?\s*(?:x|×)\s*\d+(?:\.\d+)?\s*(?:framed)?)'
                ]
                
                for pattern in dimension_patterns:
                    match = re.search(pattern, line_lower)
                    if match:
                        artwork_info['artwork_dimensions'] = match.group(1)
                        break
                        
            # Look for year patterns
            if not artwork_info.get('artwork_year'):
                year_patterns = [
                    r'\b(19\d{2}|20\d{2})\b',  # 1900-2099
                    r'\b(19\d{2}|20\d{2})\s*$'  # Year at end of line
                ]
                
                for pattern in year_patterns:
                    match = re.search(pattern, line)
                    if match:
                        year = int(match.group(1))
                        if 1900 <= year <= 2030:  # Reasonable year range
                            artwork_info['artwork_year'] = year
                            break
                
                # Look for exhibition date ranges and extract the start year
                if not artwork_info.get('artwork_year'):
                    date_range_patterns = [
                        r'(?:september|october|november|december|january|february|march|april|may|june|july|august)\s+\d{1,2}\s*[–-]\s*(?:september|october|november|december|january|february|march|april|may|june|july|august)\s+\d{1,2},?\s*(\d{4})',  # Month Day – Month Day, Year
                        r'(\d{4})\s*[–-]\s*(\d{4})',  # Year – Year
                        r'(?:through|until|until)\s+[^,]*,\s*(\d{4})',  # Through/Until Month Day, Year
                    ]
                    
                    for pattern in date_range_patterns:
                        match = re.search(pattern, line, re.IGNORECASE)
                        if match:
                            year = int(match.group(1))
                            if 1900 <= year <= 2030:
                                artwork_info['artwork_year'] = year
                                break
                            
        return artwork_info
        
    def _is_generic_gallery_image(self, img_tag, src: str) -> bool:
        """Check if image is a generic gallery image (logo, icon, etc.)"""
        src_lower = src.lower()
        alt_text = (img_tag.get('alt', '') or '').lower()
        class_list = ' '.join(img_tag.get('class', [])).lower()
        
        # Skip common generic image types
        generic_patterns = [
            'logo', 'icon', 'banner', 'header', 'footer', 'nav',
            'social', 'facebook', 'twitter', 'instagram', 'linkedin',
            'placeholder', 'loading', 'spinner', 'arrow', 'button',
            'close', 'menu', 'hamburger', 'search', 'cart', 'user',
            'profile', 'avatar', 'default', 'no-image', 'missing'
        ]
        
        # Check filename patterns
        for pattern in generic_patterns:
            if pattern in src_lower:
                return True
                
        # Check alt text patterns
        for pattern in generic_patterns:
            if pattern in alt_text:
                return True
                
        # Check CSS class patterns
        for pattern in generic_patterns:
            if pattern in class_list:
                return True
                
        # Skip images with generic dimensions (common for placeholders)
        width = img_tag.get('width')
        height = img_tag.get('height')
        if width == '1' or height == '1':
            return True
            
        return False
        
    def _extract_links(self, soup: BeautifulSoup, base_url: str) -> List[str]:
        """Extract links from page with enhanced artwork page detection"""
        links = []
        base_domain = urlparse(base_url).netloc
        
        # Extract from <a> tags - prioritize gallery-specific patterns
        for link in soup.find_all('a', href=True):
            href = link['href']
            link_text = link.get_text().strip().lower()
            
            # Check if this is a gallery-specific link
            is_gallery_link = any(keyword in link_text for keyword in [
                'artists', 'exhibitions', 'shows', 'current', 'on view', 'publications', 'information'
            ]) or any(keyword in href.lower() for keyword in [
                '/artists', '/exhibitions', '/shows', '/current', '/on-view', '/publications', '/information'
            ])
            
            full_url = self._process_link(href, base_url, base_domain)
            if full_url:
                links.append(full_url)
                logger.debug(f"Added link: {full_url} (text: '{link_text}')")
        
        # Extract from navigation menus and pagination
        for nav in soup.find_all(['nav', 'ul', 'ol'], class_=lambda x: x and any(
            keyword in ' '.join(x).lower() for keyword in 
            ['nav', 'menu', 'pagination', 'page', 'artist', 'collection', 'exhibition']
        )):
            for link in nav.find_all('a', href=True):
                href = link['href']
                full_url = self._process_link(href, base_url, base_domain)
                if full_url:
                    links.append(full_url)
        
        # Extract from image galleries and carousels
        for gallery in soup.find_all(['div', 'section'], class_=lambda x: x and any(
            keyword in ' '.join(x).lower() for keyword in 
            ['gallery', 'carousel', 'slider', 'grid', 'portfolio', 'works']
        )):
            for link in gallery.find_all('a', href=True):
                href = link['href']
                full_url = self._process_link(href, base_url, base_domain)
                if full_url:
                    links.append(full_url)
        
        # Extract from footer links (often contain important navigation)
        for footer in soup.find_all(['footer', 'div'], class_=lambda x: x and 'footer' in ' '.join(x).lower()):
            for link in footer.find_all('a', href=True):
                href = link['href']
                full_url = self._process_link(href, base_url, base_domain)
                if full_url:
                    links.append(full_url)
        
        # Extract exhibition-specific links from text content
        exhibition_links = self._extract_exhibition_links_from_text(soup, base_url, base_domain)
        links.extend(exhibition_links)
        
        # Extract parent directory links for malformed URLs
        parent_links = self._extract_parent_directory_links(links, base_domain)
        links.extend(parent_links)
        
        return list(set(links))  # Remove duplicates
        
    def _extract_exhibition_links_from_text(self, soup: BeautifulSoup, base_url: str, base_domain: str) -> List[str]:
        """Extract exhibition links from text content and exhibition listings"""
        links = []
        
        # Look for exhibition text patterns and try to construct URLs
        text_content = soup.get_text().lower()
        
        # Common exhibition URL patterns
        exhibition_patterns = [
            r'exhibitions?/([^/\s]+)',
            r'shows?/([^/\s]+)',
            r'current/([^/\s]+)',
            r'on-view/([^/\s]+)',
            r'now/([^/\s]+)'
        ]
        
        # Focus only on actual links found in HTML, not text-based URL construction
        # This prevents creating URLs that don't exist (like /current/at-rest, /shows/current-exhibition, etc.)
        
        # Also look for specific exhibition links in the page content
        for link in soup.find_all('a', href=True):
            href = link['href']
            link_text = link.get_text().strip().lower()
            
            # Check if this looks like an exhibition link
            if any(keyword in link_text for keyword in ['exhibition', 'show', 'at rest', 'frieze', 'current', 'on view']):
                full_url = self._process_link(href, base_url, base_domain)
                if full_url:
                    links.append(full_url)
        
        return links
        
    def _extract_parent_directory_links(self, links: List[str], base_domain: str) -> List[str]:
        """Extract parent directory links for malformed URLs"""
        parent_links = []
        
        for link in links:
            try:
                parsed_url = urlparse(link)
                if parsed_url.netloc != base_domain:
                    continue
                    
                path = parsed_url.path
                
                # Look for malformed exhibition URLs and extract parent directories
                if '/exhibitions/' in path:
                    # Extract the exhibitions directory
                    exhibitions_dir = f"{parsed_url.scheme}://{parsed_url.netloc}/exhibitions/"
                    if exhibitions_dir not in parent_links:
                        parent_links.append(exhibitions_dir)
                        
                if '/shows/' in path:
                    # Extract the shows directory
                    shows_dir = f"{parsed_url.scheme}://{parsed_url.netloc}/shows/"
                    if shows_dir not in parent_links:
                        parent_links.append(shows_dir)
                        
                if '/artists/' in path:
                    # Extract the artists directory
                    artists_dir = f"{parsed_url.scheme}://{parsed_url.netloc}/artists/"
                    if artists_dir not in parent_links:
                        parent_links.append(artists_dir)
                        
                if '/collection/' in path:
                    # Extract the collection directory
                    collection_dir = f"{parsed_url.scheme}://{parsed_url.netloc}/collection/"
                    if collection_dir not in parent_links:
                        parent_links.append(collection_dir)
                        
                # Look for other common gallery directories
                gallery_dirs = ['/gallery/', '/works/', '/inventory/', '/current/']
                for gallery_dir in gallery_dirs:
                    if gallery_dir in path:
                        parent_dir = f"{parsed_url.scheme}://{parsed_url.netloc}{gallery_dir}"
                        if parent_dir not in parent_links:
                            parent_links.append(parent_dir)
                            
            except Exception as e:
                logger.debug(f"Error processing parent directory for {link}: {e}")
                continue
                
        return parent_links
        
    def _is_same_domain(self, url: str, base_domain: str) -> bool:
        """Check if URL is from the same domain"""
        try:
            parsed_url = urlparse(url)
            return parsed_url.netloc == base_domain
        except:
            return False
        
    def _process_link(self, href: str, base_url: str, base_domain: str) -> Optional[str]:
        """Process a single link and return full URL if valid"""
        # Skip non-HTTP links
        if href.startswith(('mailto:', 'tel:', 'javascript:', '#', 'data:')):
            return None
            
        # Convert relative URLs to absolute
        if href.startswith('//'):
            full_url = 'https:' + href
        elif href.startswith('/'):
            full_url = urljoin(base_url, href)
        elif href.startswith('http'):
            full_url = href
        else:
            full_url = urljoin(base_url, href)
            
        # Only include links from the same domain
        parsed_url = urlparse(full_url)
        if parsed_url.netloc == base_domain:
            return full_url
            
        return None
        
    async def _discover_and_parse_pages(self, base_url: str, main_page_result: Dict[str, Any] = None):
        """Discover and parse all pages linked from the main page"""
        try:
            logger.debug(f"Starting page discovery for {base_url}")
            
            # Use the already parsed content if available
            if main_page_result and 'html_content' in main_page_result:
                content = main_page_result['html_content']
                soup = BeautifulSoup(content, 'html.parser')
                logger.debug(f"Using provided HTML content for link discovery")
            else:
                # Fallback: fetch the page again if no content provided
                content = await self._fetch_page(base_url)
                if not content:
                    logger.warning(f"Could not fetch content for {base_url} to discover links")
                    return
                soup = BeautifulSoup(content, 'html.parser')
                logger.debug(f"Fetched content for link discovery")
            
            links = self._extract_links(soup, base_url)
            logger.debug(f"Extracted {len(links)} links from page")
            if len(links) == 0:
                logger.debug("No links found, checking page content...")
                # Debug: check if we have any <a> tags
                a_tags = soup.find_all('a', href=True)
                logger.debug(f"Found {len(a_tags)} <a> tags with href")
                for i, tag in enumerate(a_tags[:5]):  # Show first 5
                    logger.debug(f"  {i+1}. {tag.get('href')} -> {tag.get_text().strip()[:50]}")
            
            # Classify and prioritize links
            prioritized_links = self._classify_and_prioritize_links(links, base_url)
            
            # Parse high-priority pages first
            high_priority = [link for link, priority in prioritized_links if priority >= 2]
            medium_priority = [link for link, priority in prioritized_links if priority == 1]
            
            logger.info(f"Found {len(high_priority)} high-priority pages, {len(medium_priority)} medium-priority pages")
            logger.info(f"Total links discovered: {len(prioritized_links)}")
            
            # Process high-priority pages first (up to 50 pages)
            await self._process_page_batch(high_priority[:50])
            
            # Then process medium-priority pages (up to 20 pages)
            await self._process_page_batch(medium_priority[:20])
                    
        except Exception as e:
            logger.error(f"Error discovering pages for {base_url}: {e}")
            
    async def _process_page_batch(self, links: List[str]):
        """Process a batch of pages with loop prevention"""
        if not links:
            return
            
        # Filter out already visited URLs and URLs currently being parsed
        unvisited_links = []
        for link in links:
            if link not in self.visited_urls and link not in self.parsing_queue:
                unvisited_links.append(link)
            else:
                logger.debug(f"Skipping already processed URL: {link}")
                
        if not unvisited_links:
            logger.debug("All URLs in batch already processed")
            return
            
        logger.debug(f"Processing {len(unvisited_links)} unvisited URLs out of {len(links)} total")
            
        tasks = []
        for link in unvisited_links:
            task = asyncio.create_task(
                self._parse_page(link)
            )
            tasks.append(task)
                
        # Process pages in smaller batches
        batch_size = config.scraping.max_concurrent_requests
        for i in range(0, len(tasks), batch_size):
            batch = tasks[i:i + batch_size]
            await asyncio.gather(*batch, return_exceptions=True)
            
            # Add delay between batches
            if i + batch_size < len(tasks):
                await asyncio.sleep(config.scraping.request_delay)
                
    def _classify_and_prioritize_links(self, links: List[str], base_url: str) -> List[tuple]:
        """Classify links by content type and return prioritized list - Universal for different site types"""
        prioritized = []
        
        # Get site-specific priorities
        site_priorities = site_parser_config.get_content_priorities(base_url)
        
        for link in links:
            content_type = self._classify_url_content(link, base_url)
            
            # Use site-specific priority if available, otherwise use default
            priority = site_priorities.get(content_type, self.content_priorities.get(content_type, 1))
            
            prioritized.append((link, priority))
            logger.debug(f"Classified {link} as {content_type} (priority: {priority})")
            
        # Sort by priority (highest first)
        prioritized.sort(key=lambda x: x[1], reverse=True)
        return prioritized
        
    def _classify_url_content(self, url: str, base_url: str) -> str:
        """Classify URL content type based on path and keywords - Universal for different art site types"""
        url_lower = url.lower()
        path = urlparse(url).path.lower()
        query = urlparse(url).query.lower()
        
        # Museum-specific patterns
        museum_patterns = [
            'collection', 'collections', 'permanent-collection', 'permanent',
            'highlights', 'featured', 'selected-works', 'masterpieces',
            'search/collection', 'object', 'artwork', 'artworks'
        ]
        
        # Gallery-specific patterns  
        gallery_patterns = [
            'inventory', 'artists', 'artist', 'works', 'artwork', 'artworks',
            'current', 'exhibitions', 'exhibition', 'shows', 'show',
            'on-view', 'now-on-view', 'current-exhibition'
        ]
        
        # Artist-specific patterns
        artist_patterns = [
            'artist-', 'artists-', 'bio', 'biography', 'portfolio',
            'paintings', 'sculptures', 'photographs', 'drawings', 'prints',
            'works', 'gallery', 'studio'
        ]
        
        # Auction house patterns
        auction_patterns = [
            'catalog', 'catalogue', 'lot', 'lots', 'sale', 'sales',
            'auction', 'auctions', 'upcoming', 'past', 'results'
        ]
        
        # Art fair patterns
        artfair_patterns = [
            'booth', 'booths', 'exhibitor', 'exhibitors', 'participants',
            'fair', 'fairs', 'biennial', 'triennial'
        ]
        
        # High-priority content types (artwork-rich pages)
        
        # Museum collections and permanent displays
        if any(keyword in path for keyword in museum_patterns):
            # Skip search results and filters
            if not any(skip in path for skip in ['search', 'filter', 'browse', 'category']):
                return 'inventory'
        
        # Gallery inventory and current exhibitions
        if any(keyword in path for keyword in gallery_patterns):
            # Check if it's current exhibition (not past/upcoming)
            if any(keyword in url_lower for keyword in ['past', 'upcoming', 'archive', 'history', 'previous', 'closed']):
                return 'generic'  # Skip past/upcoming exhibitions
            return 'inventory' if any(k in path for k in ['inventory', 'artists', 'artist', 'works']) else 'exhibition'
        
        # Artist portfolios and individual works
        if any(keyword in path for keyword in artist_patterns):
            return 'inventory'
        
        # Auction house catalogs and lots
        if any(keyword in path for keyword in auction_patterns):
            # Only current/upcoming sales, not past results
            if not any(keyword in url_lower for keyword in ['past', 'archive', 'history', 'results', 'sold']):
                return 'inventory'
        
        # Art fair booths and exhibitors
        if any(keyword in path for keyword in artfair_patterns):
            return 'inventory'
        
        # Check for specific artwork medium patterns
        artwork_mediums = [
            'painting', 'paintings', 'sculpture', 'sculptures', 'photography', 'photographs',
            'drawing', 'drawings', 'print', 'prints', 'installation', 'installations',
            'video', 'videos', 'performance', 'performances', 'digital', 'mixed-media'
        ]
        
        if any(keyword in path for keyword in artwork_mediums):
            return 'inventory'
        
        # Check for exhibition-specific patterns (broader than before)
        exhibition_indicators = [
            'exhibition', 'exhibitions', 'show', 'shows', 'current', 'on-view',
            'now-on-view', 'at-rest', 'frieze', 'biennial', 'triennial',
            'solo', 'group', 'curated', 'special'
        ]
        
        if any(keyword in path for keyword in exhibition_indicators):
            # Skip past/archived exhibitions
            if not any(keyword in url_lower for keyword in ['past', 'archive', 'history', 'previous', 'closed', 'ended']):
                return 'exhibition'
        
        # Check for artist bio/portfolio pages
        if any(keyword in path for keyword in ['bio', 'biography', 'about', 'statement', 'cv', 'resume']):
            return 'inventory'
        
        # Check for collection highlights and featured works
        if any(keyword in path for keyword in ['highlights', 'featured', 'selected', 'masterpieces', 'treasures']):
            return 'inventory'
        
        # Check for search and browse pages (usually contain artwork)
        if any(keyword in path for keyword in ['search', 'browse', 'explore', 'discover']):
            # Only if it's not a generic search page
            if not any(keyword in path for keyword in ['site-search', 'global-search', 'help']):
                return 'inventory'
        
        # Medium-priority content (generic info pages)
        generic_patterns = [
            'about', 'info', 'information', 'contact', 'visit', 'hours', 'location',
            'press', 'news', 'events', 'programs', 'education', 'support',
            'shop', 'store', 'tickets', 'membership', 'donate'
        ]
        
        if any(keyword in path for keyword in generic_patterns):
            return 'generic'
        
        # Check query parameters for content indicators
        if query:
            if any(keyword in query for keyword in ['artist', 'medium', 'year', 'collection', 'exhibition']):
                return 'inventory'
        
        # Default to medium priority for unknown content
        return 'generic'

# Global website parser instance
website_parser = WebsiteParser()
