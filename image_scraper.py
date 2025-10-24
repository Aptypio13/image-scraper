"""
Image scraper module for downloading and processing images
"""
import asyncio
import logging
import aiohttp
import aiofiles
import os
import hashlib
import uuid
import json
import imagehash
import re
from typing import Dict, Any, Optional, List, Set
from urllib.parse import urlparse, urljoin
from PIL import Image
import io
from config import config
from events import Event, EventType, ImageFoundEvent, ImageScrapeRequestEvent
from event_handler import event_handler
from ai_metadata_extractor import ai_extractor
from validation_utils import ValidationUtils

logger = logging.getLogger(__name__)

class ImageScraper:
    """Scrapes and processes images"""
    
    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
        self.running = False
        self.base_dir = "institutions"
        self.saved_count = 0
        self.metadata_entries: List[Dict[str, Any]] = []
        self.processed_image_hashes: Set[str] = set()  # Track processed image hashes for deduplication
        self.duplicate_count = 0
        
    async def start(self):
        """Start the image scraper"""
        self.running = True
        
        # Initialize AI extractor
        await ai_extractor.initialize()
        
        # Create institutions directory
        os.makedirs(self.base_dir, exist_ok=True)
        
        # Load existing metadata entries for deduplication
        await self._load_existing_metadata()
        
        # Create HTTP session
        timeout = aiohttp.ClientTimeout(total=config.scraping.request_timeout)
        connector = aiohttp.TCPConnector()
        self.session = aiohttp.ClientSession(
            timeout=timeout,
            headers={'User-Agent': config.scraping.user_agents[0]},
            connector=connector
        )
        
        # Subscribe to events
        event_handler.subscribe(EventType.IMAGE_FOUND, self._handle_image_found)
        event_handler.subscribe(EventType.IMAGE_SCRAPE_REQUEST, self._handle_scrape_request)
        
        logger.info(f"Image scraper started - saving to {self.base_dir}/")
        
    async def _load_existing_metadata(self):
        """Load existing metadata entries for deduplication"""
        try:
            if os.path.exists(self.base_dir):
                for institution in os.listdir(self.base_dir):
                    institution_path = os.path.join(self.base_dir, institution)
                    if os.path.isdir(institution_path):
                        metadata_file = os.path.join(institution_path, 'metadata.json')
                        if os.path.exists(metadata_file):
                            async with aiofiles.open(metadata_file, 'r', encoding='utf-8') as f:
                                content = await f.read()
                                if content.strip():
                                    metadata_entries = json.loads(content)
                                    for entry in metadata_entries:
                                        # Load both image_id (URL-based) and image_hash (content-based) for deduplication
                                        if 'image_id' in entry:
                                            self.processed_image_hashes.add(entry['image_id'])
                                            self.metadata_entries.append(entry)
                                        if 'image_hash' in entry:
                                            self.processed_image_hashes.add(entry['image_hash'])
                                            
            logger.info(f"Loaded {len(self.processed_image_hashes)} existing image hashes for deduplication")
        except Exception as e:
            logger.warning(f"Could not load existing metadata: {e}")
            self.processed_image_hashes = set()
            self.metadata_entries = []
    
    async def _save_all_metadata(self):
        """Save all metadata entries to their respective institution files"""
        try:
            # Group metadata by institution
            institution_metadata = {}
            for entry in self.metadata_entries:
                institution = self._get_institution_from_url(entry.get('source_url', ''))
                if institution not in institution_metadata:
                    institution_metadata[institution] = []
                institution_metadata[institution].append(entry)
            
            # Save each institution's metadata
            for institution, entries in institution_metadata.items():
                institution_dir = os.path.join(self.base_dir, institution)
                os.makedirs(institution_dir, exist_ok=True)
                metadata_file = os.path.join(institution_dir, 'metadata.json')
                
                async with aiofiles.open(metadata_file, 'w', encoding='utf-8') as f:
                    await f.write(json.dumps(entries, indent=2, ensure_ascii=False))
                    
            logger.info(f"Saved metadata for {len(institution_metadata)} institutions")
        except Exception as e:
            logger.error(f"Could not save metadata: {e}")
        
    async def stop(self):
        """Stop the image scraper"""
        self.running = False
        
        # Save final metadata
        await self._save_all_metadata()
        
        if self.session:
            await self.session.close()
            
        logger.info("Image scraper stopped")
        
    async def _handle_image_found(self, event: Event):
        """Handle image found event"""
        image_url = event.data.get('image_url')
        page_url = event.data.get('page_url')
        metadata = event.data.get('metadata', {})
        
        if not image_url:
            logger.error("No image URL in image found event")
            return
            
        try:
            await self.scrape_image(image_url, page_url, metadata)
        except Exception as e:
            logger.error(f"Error scraping image {image_url}: {e}")
            
    async def _handle_scrape_request(self, event: Event):
        """Handle image scrape request event"""
        url = event.data.get('url')
        image_urls = event.data.get('image_urls', [])
        
        if not image_urls:
            logger.error("No image URLs in scrape request")
            return
            
        try:
            await self.scrape_images_batch(url, image_urls)
        except Exception as e:
            logger.error(f"Error scraping images for {url}: {e}")
            
    async def scrape_image(self, image_url: str, page_url: str, metadata: Dict[str, Any]):
        """Scrape a single image with deduplication"""
        logger.debug(f"Scraping image: {image_url}")
        
        try:
            # Download image
            image_data, content_type = await self._download_image(image_url)
            if not image_data:
                logger.warning(f"Failed to download image: {image_url}")
                return
                
            # Create unique identifier based on image URL and page URL
            # This ensures same image at different locations gets different IDs
            unique_identifier = f"{image_url}|{page_url}"
            image_id = hashlib.sha1(unique_identifier.encode('utf-8')).hexdigest()
            
            # Check for duplicate based on URL combination (not content)
            if image_id in self.processed_image_hashes:
                self.duplicate_count += 1
                logger.debug(f"Duplicate image URL detected (ID: {image_id[:8]}...), skipping")
                return
            
            # Also check for content-based duplicates using image data hash
            content_hash = hashlib.sha1(image_data).hexdigest()
            if content_hash in self.processed_image_hashes:
                self.duplicate_count += 1
                logger.debug(f"Duplicate image content detected (content hash: {content_hash[:8]}...), skipping")
                return
                
            # Process image
            processed_data, image_info = await self._process_image(image_data, content_type)
            
            # Update metadata with image info
            metadata.update(image_info)
            metadata['content_type'] = content_type
            
            # Determine institution from URL
            institution = self._get_institution_from_url(page_url)
            
            # Save to file system with new structure
            logger.debug(f"About to call _save_image_to_institution_folder for {image_url}")
            saved_image_id = await self._save_image_to_institution_folder(
                processed_data, image_url, page_url, metadata, institution, image_id, content_hash
            )
            logger.debug(f"_save_image_to_institution_folder returned: {saved_image_id}")
            
            if saved_image_id:
                # Mark both URL-based ID and content hash as processed
                self.processed_image_hashes.add(image_id)
                self.processed_image_hashes.add(content_hash)
                self.saved_count += 1
                logger.info(f"Successfully saved image: {saved_image_id} ({self.saved_count} total, {self.duplicate_count} duplicates skipped)")
            
        except Exception as e:
            logger.error(f"Error scraping image {image_url}: {e}")
            
    async def scrape_images_batch(self, page_url: str, image_urls: list):
        """Scrape multiple images from a page"""
        logger.info(f"Scraping {len(image_urls)} images from {page_url}")
        
        # Process images in batches
        batch_size = config.scraping.max_concurrent_requests
        for i in range(0, len(image_urls), batch_size):
            batch = image_urls[i:i + batch_size]
            
            # Create tasks for batch
            tasks = []
            for img_url in batch:
                task = asyncio.create_task(
                    self.scrape_image(img_url, page_url, {})
                )
                tasks.append(task)
                
            # Wait for batch to complete
            await asyncio.gather(*tasks, return_exceptions=True)
            
            # Add delay between batches
            if i + batch_size < len(image_urls):
                await asyncio.sleep(config.scraping.request_delay)
                
    async def _download_image(self, image_url: str) -> tuple[Optional[bytes], Optional[str]]:
        """Download image from URL with retry logic and anti-bot measures"""
        import random
        
        # Add timeout to prevent infinite retries
        try:
            return await asyncio.wait_for(self._download_image_with_retries(image_url), timeout=60)
        except asyncio.TimeoutError:
            logger.warning(f"Timeout downloading image: {image_url}")
            return None, None
    
    async def _download_image_with_retries(self, image_url: str) -> tuple[Optional[bytes], Optional[str]]:
        """Download image with retry logic"""
        import random
        
        # Try multiple approaches for downloading images
        for attempt in range(config.scraping.max_retries):
            try:
                # Rotate user agent and add headers for each attempt
                user_agent = random.choice(config.scraping.user_agents)
                headers = {
                    'User-Agent': user_agent,
                    'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.9',
                    'Accept-Encoding': 'gzip, deflate, br',
                    'DNT': '1',
                    'Connection': 'keep-alive',
                    'Referer': image_url.split('/')[0] + '//' + image_url.split('/')[2] + '/',
                    'Sec-Fetch-Dest': 'image',
                    'Sec-Fetch-Mode': 'no-cors',
                    'Sec-Fetch-Site': 'cross-site'
                }
                
                # Create a new session for this request with different headers
                timeout = aiohttp.ClientTimeout(total=config.scraping.request_timeout)
                connector = aiohttp.TCPConnector()
                async with aiohttp.ClientSession(timeout=timeout, headers=headers, connector=connector) as session:
                    async with session.get(image_url) as response:
                        if response.status == 200:
                            content_type = response.headers.get('content-type', '')
                            
                            # Check if it's an image
                            if not content_type.startswith('image/'):
                                logger.warning(f"Not an image: {image_url} ({content_type})")
                                return None, None
                                
                            image_data = await response.read()
                            logger.debug(f"Downloaded image: {image_url} ({len(image_data)} bytes)")
                            return image_data, content_type
                        elif response.status == 403 and attempt < config.scraping.max_retries - 1:
                            logger.warning(f"HTTP 403 for image: {image_url}, retrying with different headers (attempt {attempt + 1})")
                            await asyncio.sleep(config.scraping.request_delay * (attempt + 1))
                            continue
                        else:
                            logger.warning(f"HTTP {response.status} for image: {image_url}")
                            break
                            
            except Exception as e:
                if attempt < config.scraping.max_retries - 1:
                    logger.warning(f"Error downloading image {image_url} (attempt {attempt + 1}): {e}, retrying...")
                    await asyncio.sleep(config.scraping.request_delay * (attempt + 1))
                else:
                    logger.error(f"Error downloading image {image_url} after {config.scraping.max_retries} attempts: {e}")
                    break
        
        # If all aiohttp attempts failed, try cloudscraper as fallback
        logger.info(f"Trying cloudscraper fallback for image: {image_url}")
        cloudscraper_result = self._download_image_with_cloudscraper(image_url)
        if cloudscraper_result[0]:
            return cloudscraper_result
            
        return None, None
    
    def _download_image_with_cloudscraper(self, image_url: str) -> tuple[Optional[bytes], Optional[str]]:
        """Download image using cloudscraper as fallback"""
        try:
            import cloudscraper
            import random
            
            # Try different browser configurations
            browsers = ['chrome', 'firefox']
            
            for browser in browsers:
                try:
                    scraper = cloudscraper.create_scraper(
                        browser={
                            'browser': browser,
                            'platform': 'windows',
                            'mobile': False
                        }
                    )
                    
                    # Add realistic headers
                    headers = {
                        'User-Agent': random.choice(config.scraping.user_agents),
                        'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8',
                        'Accept-Language': 'en-US,en;q=0.9',
                        'Accept-Encoding': 'gzip, deflate, br',
                        'DNT': '1',
                        'Connection': 'keep-alive',
                        'Referer': image_url.split('/')[0] + '//' + image_url.split('/')[2] + '/',
                        'Sec-Fetch-Dest': 'image',
                        'Sec-Fetch-Mode': 'no-cors',
                        'Sec-Fetch-Site': 'cross-site'
                    }
                    
                    response = scraper.get(image_url, headers=headers, timeout=config.scraping.request_timeout)
                    
                    if response.status_code == 200:
                        content_type = response.headers.get('content-type', '')
                        
                        # Check if it's an image
                        if not content_type.startswith('image/'):
                            logger.warning(f"Not an image: {image_url} ({content_type})")
                            continue
                            
                        image_data = response.content
                        logger.debug(f"Downloaded image with cloudscraper ({browser}): {image_url} ({len(image_data)} bytes)")
                        return image_data, content_type
                    else:
                        logger.warning(f"Cloudscraper HTTP {response.status_code} for image: {image_url} with {browser}")
                        
                except Exception as e:
                    logger.warning(f"Cloudscraper error with {browser} for image {image_url}: {e}")
                    continue
                    
            logger.error(f"All cloudscraper attempts failed for image: {image_url}")
            return None, None
            
        except Exception as e:
            logger.error(f"Cloudscraper fallback error for image {image_url}: {e}")
            return None, None
            
    async def _process_image(self, image_data: bytes, content_type: str) -> tuple[bytes, Dict[str, Any]]:
        """Process and optimize image"""
        try:
            # Open image with PIL
            image = Image.open(io.BytesIO(image_data))
            
            # Get image info
            image_info = {
                'width': image.width,
                'height': image.height,
                'format': image.format,
                'mode': image.mode
            }
            
            # Convert to RGB if necessary (for JPEG compatibility)
            if image.mode in ('RGBA', 'LA', 'P'):
                # Create white background
                background = Image.new('RGB', image.size, (255, 255, 255))
                if image.mode == 'P':
                    image = image.convert('RGBA')
                background.paste(image, mask=image.split()[-1] if image.mode == 'RGBA' else None)
                image = background
                
            # Optimize image (resize if too large)
            max_size = 2048
            if max(image.width, image.height) > max_size:
                image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                image_info['width'] = image.width
                image_info['height'] = image.height
                
            # Save optimized image
            output = io.BytesIO()
            image.save(output, format='JPEG', quality=85, optimize=True)
            processed_data = output.getvalue()
            
            logger.debug(f"Processed image: {len(image_data)} -> {len(processed_data)} bytes")
            return processed_data, image_info
            
        except Exception as e:
            logger.error(f"Error processing image: {e}")
            # Return original data if processing fails
            return image_data, {}
            
            
    def _get_institution_from_url(self, url: str) -> str:
        """Extract institution name from URL"""
        parsed_url = urlparse(url)
        domain = parsed_url.netloc.lower()
        
        # Map domains to institution names
        institution_map = {
            'jamesfuentes.com': 'James Fuentes Gallery',
            '56henry.nyc': '56 Henry',
            'guggenheim.org': 'Guggenheim Museum',
            'moma.org': 'Museum of Modern Art',
            'metmuseum.org': 'Metropolitan Museum of Art',
            'whitney.org': 'Whitney Museum',
            'brooklynmuseum.org': 'Brooklyn Museum'
        }
        
        # Check for exact matches first
        if domain in institution_map:
            return institution_map[domain]
            
        # Check for partial matches
        for key, value in institution_map.items():
            if key in domain:
                return value
                
        # Default to domain name
        return domain.replace('www.', '').replace('.com', '').replace('.org', '').title()
    
    def _unhash_image_id(self, image_id: str) -> tuple:
        """Convert image_id back to original image_url and page_url"""
        # This is a reverse lookup - in practice, you'd store the mapping
        # For now, we can't reverse SHA-1, but we can search metadata
        for entry in self.metadata_entries:
            if entry.get('image_id') == image_id:
                return entry.get('image_url', ''), entry.get('source_url', '')
        return '', ''
        
    async def _save_image_to_institution_folder(self, image_data: bytes, image_url: str, 
                                               page_url: str, metadata: Dict[str, Any], 
                                               institution: str, image_id: str, content_hash: str) -> Optional[str]:
        """Save image to institution-specific folder with UUID naming"""
        logger.debug(f"_save_image_to_institution_folder called for {image_url}")
        logger.debug(f"Parameters - institution: {institution}, image_id: {image_id}, content_hash: {content_hash}")
        try:
            # Create institution folder
            institution_dir = os.path.join(self.base_dir, institution)
            os.makedirs(institution_dir, exist_ok=True)
            logger.debug(f"Created institution directory: {institution_dir}")
            
            # Use image hash as filename (image_id is now the hash)
            filename = f"{image_id}.jpg"
            filepath = os.path.join(institution_dir, filename)
            logger.debug(f"Created filepath: {filepath}")
            
            # Check if file already exists
            if os.path.exists(filepath):
                logger.debug(f"Image already exists: {filename}")
                logger.debug(f"Image already exists, returning {image_id}")
                return image_id
            
            # Save image to file
            async with aiofiles.open(filepath, 'wb') as f:
                await f.write(image_data)
            logger.debug(f"Saved image to {filepath}")
            
            # Extract artwork information from metadata and page context
            logger.debug(f"About to extract artwork info for {image_url}")
            artwork_info = await self._extract_artwork_info(image_url, page_url, metadata, institution)
            logger.debug(f"Extracted artwork info: {artwork_info}")
            
            # Create metadata entry (image_id is now URL-based hash)
            metadata_entry = {
                "Show": artwork_info.get('show', 'inventory'),
                "image_id": image_id,  # URL-based hash
                "artist": artwork_info.get('artist', 'Unknown Artist'),
                "title": artwork_info.get('title', 'Untitled'),
                "material": artwork_info.get('material', 'Unknown medium'),
                "width": artwork_info.get('width', 0.0),
                "height": artwork_info.get('height', 0.0),
                "year": artwork_info.get('year', None),
                "image_url": image_url,
                "image_hash": content_hash,  # Content-based hash for deduplication
                "source_url": page_url,
                "artist_confidence": artwork_info.get('artist_confidence', 0.5),
                "work_confidence": artwork_info.get('work_confidence', 0.5)
            }
            
            # Check if image_id already exists and update or add
            existing_index = None
            for i, entry in enumerate(self.metadata_entries):
                if entry.get('image_id') == image_id:
                    existing_index = i
                    break
            
            if existing_index is not None:
                # Update existing entry
                self.metadata_entries[existing_index] = metadata_entry
                logger.debug(f"Updated existing metadata entry for image_id: {image_id}")
            else:
                # Add new entry
                self.metadata_entries.append(metadata_entry)
                logger.debug(f"Added new metadata entry for image_id: {image_id}")
                logger.debug(f"Added metadata entry, total entries: {len(self.metadata_entries)}")
            
            # Update metadata.json file
            logger.debug(f"About to update metadata file for {institution_dir}")
            try:
                await self._update_metadata_file(institution_dir)
                logger.debug(f"Finished updating metadata file for {institution_dir}")
            except Exception as e:
                logger.error(f"Error in _update_metadata_file: {e}")
                import traceback
                logger.error(f"Traceback: {traceback.format_exc()}")
            
            return image_id
            
        except Exception as e:
            logger.error(f"Error saving image to institution folder: {e}")
            return None
            
    async def _extract_artwork_info(self, image_url: str, page_url: str, metadata: Dict[str, Any], 
                             institution: str) -> Dict[str, Any]:
        """Extract artwork information from various sources with AI enhancement"""
        artwork_info = {
            'show': 'inventory',
            'artist': '',  # Empty if not found
            'title': '',   # Empty if not found
            'material': '', # Empty if not found
            'width': None,  # None if not found
            'height': None, # None if not found
            'year': None,   # None if not found
            'artist_confidence': 0.0,
            'work_confidence': 0.0
        }
        
        # Determine content type and show name
        content_type = self._classify_page_content(page_url)
        artwork_info['show'] = self._extract_show_name(page_url, institution, content_type)
        
        # Try AI extraction first if enabled
        if ai_extractor.enabled:
            try:
                # Prepare context text for AI
                context_text = self._prepare_context_text(metadata, page_url)
                
                # Extract metadata using AI
                ai_metadata = await ai_extractor.extract_metadata(
                    image_url, page_url, context_text, metadata
                )
                
                if ai_metadata and ai_metadata.get('confidence', 0) > 0.5:
                    # Additional validation for AI results
                    title = ai_metadata.get('title', '').strip()
                    artist = ai_metadata.get('artist', '').strip()
                    material = ai_metadata.get('material', '').strip()
                    
                    # Only use AI results if they pass validation
                    if self._validate_ai_metadata(title, artist, material):
                        artwork_info['title'] = title
                        artwork_info['artist'] = artist
                        artwork_info['material'] = material
                        artwork_info['year'] = ai_metadata.get('year')
                        artwork_info['work_confidence'] = ai_metadata.get('confidence', 0.0)
                        artwork_info['artist_confidence'] = ai_metadata.get('confidence', 0.0)
                    
                    # Extract dimensions from AI result if available
                    if ai_metadata.get('dimensions'):
                        dimensions = self._parse_dimensions_from_text(ai_metadata['dimensions'])
                        if dimensions:
                            artwork_info['width'] = dimensions.get('width')
                            artwork_info['height'] = dimensions.get('height')
                    
                    logger.debug(f"AI extracted metadata for {image_url}: {ai_metadata}")
                    return artwork_info
                    
            except Exception as e:
                logger.warning(f"AI metadata extraction failed, falling back to traditional methods: {e}")
        
        # Fallback to traditional extraction methods
        # Enhanced artist extraction with multiple sources - prioritize contextual metadata
        artist_info = self._extract_artist_info(image_url, page_url, metadata)
        if not artist_info['name'] and 'artwork_artist' in metadata and metadata['artwork_artist']:
            artist_info['name'] = metadata['artwork_artist']
            artist_info['confidence'] = 0.9  # High confidence for contextual data
        if artist_info['name']:
            artwork_info['artist'] = artist_info['name']
            artwork_info['artist_confidence'] = artist_info['confidence']
        
        # Enhanced title extraction - prioritize contextual metadata
        title_info = self._extract_title_info(image_url, page_url, metadata)
        if not title_info['title'] and 'artwork_title' in metadata and metadata['artwork_title']:
            title_info['title'] = metadata['artwork_title']
            title_info['confidence'] = 0.9  # High confidence for contextual data
        if title_info['title']:
            artwork_info['title'] = title_info['title']
            artwork_info['work_confidence'] = title_info['confidence']
            
        # Extract dimensions and convert to centimeters
        dimensions = self._extract_dimensions_in_cm(metadata, image_url, page_url)
        if dimensions['width'] is not None:
            artwork_info['width'] = dimensions['width']
        if dimensions['height'] is not None:
            artwork_info['height'] = dimensions['height']
            
        # Extract material information - prioritize contextual metadata
        material = self._extract_material_info(image_url, page_url, metadata)
        if not material and 'artwork_material' in metadata and metadata['artwork_material']:
            material = metadata['artwork_material']
        if material:
            artwork_info['material'] = material
            
        # Try to extract year from filename or URL - prioritize contextual metadata
        year = self._extract_year_from_string(image_url) or self._extract_year_from_string(page_url)
        if not year and 'artwork_year' in metadata and metadata['artwork_year']:
            year = metadata['artwork_year']
        if year:
            artwork_info['year'] = year
            
        return artwork_info
    
    def _prepare_context_text(self, metadata: Dict[str, Any], page_url: str) -> str:
        """Prepare context text for AI extraction"""
        context_parts = []
        
        # Add alt text (most important for artwork identification)
        if metadata.get('alt_text'):
            context_parts.append(f"Alt text: {metadata['alt_text']}")
        
        # Add title (often contains artwork information)
        if metadata.get('title'):
            context_parts.append(f"Title: {metadata['title']}")
        
        # Add contextual metadata with better labeling
        if metadata.get('artwork_title'):
            context_parts.append(f"Artwork title: {metadata['artwork_title']}")
        if metadata.get('artwork_artist'):
            context_parts.append(f"Artist: {metadata['artwork_artist']}")
        if metadata.get('artwork_material'):
            context_parts.append(f"Material: {metadata['artwork_material']}")
        if metadata.get('artwork_dimensions'):
            context_parts.append(f"Dimensions: {metadata['artwork_dimensions']}")
        if metadata.get('artwork_year'):
            context_parts.append(f"Year: {metadata['artwork_year']}")
        
        # Add surrounding text context if available
        if metadata.get('surrounding_text'):
            context_parts.append(f"Surrounding text: {metadata['surrounding_text'][:500]}")
        
        # Add page URL context with more specific information
        if 'exhibition' in page_url.lower():
            context_parts.append("Context: Exhibition page - look for specific artwork titles and artist names")
            context_parts.append("Look for italicized titles, quoted titles, and artwork descriptions")
        elif 'artist' in page_url.lower():
            context_parts.append("Context: Artist page - artist name should be clear")
        elif 'collection' in page_url.lower():
            context_parts.append("Context: Collection page - look for artwork details")
        elif 'inventory' in page_url.lower():
            context_parts.append("Context: Inventory page - look for artwork catalog information")
        
        # Add specific guidance for 56henry.nyc
        if '56henry' in page_url.lower():
            context_parts.append("SPECIFIC: This is 56 Henry gallery - look for italicized artwork titles and detailed exhibition descriptions")
            context_parts.append("Look for patterns like 'Artist Name, Title' or italicized titles in exhibition text")
        
        # Add warning about avoiding generic information
        context_parts.append("IMPORTANT: Extract only specific artwork information, not exhibition or gallery names")
        
        return " | ".join(context_parts)
    
    def _validate_ai_metadata(self, title: str, artist: str, material: str) -> bool:
        """Validate AI-extracted metadata to ensure quality"""
        metadata = {'title': title, 'artist': artist, 'material': material}
        return ValidationUtils.validate_metadata(metadata)
    
    def _parse_dimensions_from_text(self, dimensions_text: str) -> Optional[Dict[str, float]]:
        """Parse dimensions from text and convert to inches"""
        return ValidationUtils.parse_dimensions(dimensions_text)
        
    def _extract_artist_info(self, image_url: str, page_url: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        """Extract artist information with high accuracy"""
        # Try to extract from image metadata first (highest confidence)
        if 'alt_text' in metadata and metadata['alt_text']:
            alt_text = metadata['alt_text'].strip()
            # Look for artist patterns in alt text
            artist_patterns = [
                r'^([A-Z][a-z]+ [A-Z][a-z]+)',  # First Last
                r'by ([A-Z][a-z]+ [A-Z][a-z]+)',  # "by First Last"
                r'([A-Z][a-z]+ [A-Z][a-z]+) -',  # "First Last -"
            ]
            
            for pattern in artist_patterns:
                match = re.search(pattern, alt_text)
                if match:
                    artist_name = match.group(1).strip()
                    if ValidationUtils.is_valid_artist(artist_name):
                        return {'name': artist_name, 'confidence': 0.9}
                        
        # Try to extract from URL path
        artist_from_url = self._extract_artist_from_url(page_url)
        if artist_from_url and ValidationUtils.is_valid_artist(artist_from_url):
            return {'name': artist_from_url, 'confidence': 0.7}
                
        return {'name': '', 'confidence': 0.0}
        
    def _extract_title_info(self, image_url: str, page_url: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        """Extract title information"""
        # Try to extract from image metadata
        if 'alt_text' in metadata and metadata['alt_text']:
            alt_text = metadata['alt_text'].strip()
            # Look for title patterns
            if ' - ' in alt_text:
                parts = alt_text.split(' - ', 1)
                if len(parts) > 1:
                    title = parts[1].strip()
                    if ValidationUtils.is_valid_title(title):
                        return {'title': title, 'confidence': 0.8}
            elif alt_text and ValidationUtils.is_valid_title(alt_text):
                return {'title': alt_text, 'confidence': 0.6}
                
        if 'title' in metadata and metadata['title']:
            title = metadata['title'].strip()
            if ValidationUtils.is_valid_title(title):
                return {'title': title, 'confidence': 0.7}
                
        return {'title': '', 'confidence': 0.0}
        
    def _extract_dimensions_in_cm(self, metadata: Dict[str, Any], image_url: str, page_url: str) -> Dict[str, Any]:
        """Extract dimensions and convert to inches"""
        if 'width' in metadata and 'height' in metadata:
            try:
                width = float(metadata['width'])
                height = float(metadata['height'])
                
                # Convert pixels to inches (assuming 150 DPI)
                width_inches = round(width / 150.0, 2)
                height_inches = round(height / 150.0, 2)
                
                return {'width': width_inches, 'height': height_inches}
            except (ValueError, TypeError):
                pass
                
        return {'width': None, 'height': None}
        
    def _extract_material_info(self, image_url: str, page_url: str, metadata: Dict[str, Any]) -> str:
        """Extract material information"""
        # Common art materials
        materials = [
            'oil on canvas', 'acrylic on canvas', 'watercolor on paper',
            'charcoal on paper', 'pencil on paper', 'ink on paper',
            'mixed media', 'photography', 'digital print', 'lithograph',
            'etching', 'woodcut', 'sculpture', 'bronze', 'marble',
            'ceramic', 'glass', 'fiber', 'textile'
        ]
        
        # Check alt text and title for material keywords
        text_to_check = []
        if 'alt_text' in metadata:
            text_to_check.append(metadata['alt_text'].lower())
        if 'title' in metadata:
            text_to_check.append(metadata['title'].lower())
            
        for text in text_to_check:
            for material in materials:
                if material in text:
                    return material
                    
        return ''  # Empty if not found
        
        
    def _classify_page_content(self, page_url: str) -> str:
        """Classify page content type - Universal for different art site types"""
        url_lower = page_url.lower()
        path = urlparse(page_url).path.lower()
        query = urlparse(page_url).query.lower()
        
        # Museum patterns
        museum_patterns = [
            'collection', 'collections', 'permanent-collection', 'permanent',
            'highlights', 'featured', 'selected-works', 'masterpieces',
            'search/collection', 'object', 'artwork', 'artworks'
        ]
        
        # Gallery patterns
        gallery_patterns = [
            'inventory', 'artists', 'artist', 'works', 'artwork', 'artworks',
            'current', 'exhibitions', 'exhibition', 'shows', 'show',
            'on-view', 'now-on-view', 'current-exhibition'
        ]
        
        # Artist patterns
        artist_patterns = [
            'artist-', 'artists-', 'bio', 'biography', 'portfolio',
            'paintings', 'sculptures', 'photographs', 'drawings', 'prints',
            'works', 'gallery', 'studio'
        ]
        
        # Auction house patterns
        auction_patterns = [
            'catalog', 'catalogue', 'lot', 'lots', 'sale', 'sales',
            'auction', 'auctions'
        ]
        
        # Art fair patterns
        artfair_patterns = [
            'booth', 'booths', 'exhibitor', 'exhibitors', 'participants',
            'fair', 'fairs', 'biennial', 'triennial'
        ]
        
        # High-priority content (artwork-rich pages)
        if any(keyword in path for keyword in museum_patterns):
            return 'inventory'
        
        if any(keyword in path for keyword in gallery_patterns):
            # Check if it's current exhibition (not past/upcoming)
            if any(keyword in url_lower for keyword in ['past', 'upcoming', 'archive', 'history', 'previous', 'closed']):
                return 'generic'
            return 'inventory' if any(k in path for k in ['inventory', 'artists', 'artist', 'works']) else 'exhibition'
        
        if any(keyword in path for keyword in artist_patterns):
            return 'inventory'
        
        if any(keyword in path for keyword in auction_patterns):
            # Only current/upcoming sales, not past results
            if not any(keyword in url_lower for keyword in ['past', 'archive', 'history', 'results', 'sold']):
                return 'inventory'
        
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
        
        # Check for exhibition-specific patterns
        exhibition_indicators = [
            'exhibition', 'exhibitions', 'show', 'shows', 'current', 'on-view',
            'now-on-view', 'at-rest', 'frieze', 'biennial', 'triennial',
            'solo', 'group', 'curated', 'special'
        ]
        
        if any(keyword in path for keyword in exhibition_indicators):
            # Skip past/archived exhibitions
            if not any(keyword in url_lower for keyword in ['past', 'archive', 'history', 'previous', 'closed', 'ended']):
                return 'exhibition'
        
        # Check query parameters for content indicators
        if query:
            if any(keyword in query for keyword in ['artist', 'medium', 'year', 'collection', 'exhibition']):
                return 'inventory'
        
        # Default to generic
        return 'generic'
            
    def _extract_show_name(self, page_url: str, institution: str, content_type: str) -> str:
        """Extract show/exhibition name from URL"""
        if content_type == 'inventory':
            return 'inventory'
        elif content_type == 'exhibition':
            # Try to extract exhibition name from URL
            path = urlparse(page_url).path
            path_parts = [part for part in path.split('/') if part and part not in ['exhibitions', 'shows', 'current']]
            if path_parts:
                # Take the last meaningful part as exhibition name
                exhibition_name = path_parts[-1].replace('-', ' ').title()
                return f"{exhibition_name} - {institution}"
            else:
                return f"Current Exhibition - {institution}"
        else:
            return 'inventory'
            
    def _extract_artist_from_url(self, page_url: str) -> Optional[str]:
        """Extract artist name from URL path"""
        path = urlparse(page_url).path.lower()
        
        # Look for artist names in URL structure
        if '/artist/' in path or '/artists/' in path:
            # Extract the part after /artist/ or /artists/
            parts = path.split('/artist')
            if len(parts) > 1:
                artist_part = parts[1].strip('/').split('/')[0]
                # Clean up the artist name
                artist_name = artist_part.replace('-', ' ').replace('_', ' ').title()
                return artist_name
                
        return None
        
    def _extract_year_from_string(self, text: str) -> Optional[int]:
        """Extract year from string (looks for 4-digit years)"""
        import re
        years = re.findall(r'\b(19|20)\d{2}\b', text)
        if years:
            try:
                return int(years[-1])  # Return the last (most recent) year found
            except ValueError:
                pass
        return None
        
    async def _update_metadata_file(self, institution_dir: str):
        """Update the metadata.json file for the institution"""
        try:
            metadata_file = os.path.join(institution_dir, 'metadata.json')
            logger.debug(f"_update_metadata_file called for {institution_dir}")
            logger.debug(f"Metadata file path: {metadata_file}")
            
            # Filter metadata entries for this institution
            institution_entries = []
            institution_name = os.path.basename(institution_dir)
            logger.debug(f"Filtering metadata for institution: '{institution_name}'")
            logger.debug(f"Total metadata entries: {len(self.metadata_entries)}")
            
            for entry in self.metadata_entries:
                entry_institution = self._get_institution_from_url(entry.get('source_url', ''))
                logger.debug(f"Entry institution: '{entry_institution}', Source URL: {entry.get('source_url', '')}")
                if entry_institution == institution_name:
                    institution_entries.append(entry)
                    logger.debug(f"Added entry for institution: {institution_name}")
            
            logger.debug(f"Filtered {len(institution_entries)} entries for {institution_name}")
            
            # Write institution-specific metadata entries to file
            if institution_entries:
                async with aiofiles.open(metadata_file, 'w', encoding='utf-8') as f:
                    await f.write(json.dumps(institution_entries, indent=2, ensure_ascii=False))
                logger.debug(f"Successfully wrote {len(institution_entries)} entries to {metadata_file}")
            else:
                logger.debug(f"No entries to write for {institution_name}")
                
        except Exception as e:
            logger.error(f"Error updating metadata file: {e}")
            
            
    async def get_image_stats(self) -> Dict[str, Any]:
        """Get image scraping statistics"""
        try:
            total_images = 0
            total_size = 0
            institutions = []
            
            if os.path.exists(self.base_dir):
                for institution in os.listdir(self.base_dir):
                    institution_path = os.path.join(self.base_dir, institution)
                    if os.path.isdir(institution_path):
                        # Count images in institution folder
                        image_files = [f for f in os.listdir(institution_path) 
                                     if f.lower().endswith('.jpg')]
                        institution_size = sum(os.path.getsize(os.path.join(institution_path, f)) 
                                             for f in image_files if os.path.isfile(os.path.join(institution_path, f)))
                        
                        institutions.append({
                            'name': institution,
                            'images': len(image_files),
                            'size_mb': round(institution_size / (1024 * 1024), 2)
                        })
                        
                        total_images += len(image_files)
                        total_size += institution_size
                
            return {
                'total_images': total_images,
                'total_size_bytes': total_size,
                'total_size_mb': round(total_size / (1024 * 1024), 2),
                'saved_count': self.saved_count,
                'duplicates_skipped': self.duplicate_count,
                'institutions': institutions,
                'base_directory': self.base_dir
            }
        except Exception as e:
            logger.error(f"Error getting image stats: {e}")
            return {
                'total_images': 0,
                'total_size_bytes': 0,
                'total_size_mb': 0,
                'saved_count': self.saved_count,
                'duplicates_skipped': self.duplicate_count,
                'institutions': [],
                'base_directory': self.base_dir
            }

# Global image scraper instance
image_scraper = ImageScraper()
