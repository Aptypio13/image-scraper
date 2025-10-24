"""
Validation utilities for image scraping and metadata processing
"""
import re
from typing import Dict, Any, Optional, List

class ValidationUtils:
    """Common validation utilities for the image scraper"""
    
    # Invalid artist names that should be filtered out
    INVALID_ARTISTS = [
        'kung fu', 'big peep', 'liquors sally', 'im vain',
        'gallery', 'museum', 'exhibition', 'show', 'current',
        'untitled', 'unknown', 'artist', 'work', 'artwork',
        'henry', 'nyc', 'gallery', 'space'
    ]
    
    # Generic materials that need context to be valid
    GENERIC_MATERIALS = ['linen', 'canvas', 'paper', 'board', 'wood', 'metal']
    
    # Exhibition indicators that suggest a title is actually an exhibition name
    EXHIBITION_INDICATORS = [
        'exhibition', 'show', 'gallery', 'current', 'upcoming',
        'opening', 'closing', 'through', 'until', 'henry'
    ]
    
    # Image size thresholds
    MIN_IMAGE_SIZE = 150
    
    @staticmethod
    def is_valid_artist(artist: str) -> bool:
        """Check if artist name is valid and not generic"""
        if not artist or not artist.strip():
            return False
            
        artist_lower = artist.lower().strip()
        return artist_lower not in ValidationUtils.INVALID_ARTISTS
    
    @staticmethod
    def is_valid_material(material: str) -> bool:
        """Check if material description is valid and not too generic"""
        if not material or not material.strip():
            return False
            
        material_lower = material.lower().strip()
        
        # If it's a generic material without context, it's not useful
        if material_lower in ValidationUtils.GENERIC_MATERIALS and len(material.split()) == 1:
            return False
            
        return True
    
    @staticmethod
    def is_valid_title(title: str) -> bool:
        """Check if title is valid and not an exhibition name"""
        if not title or not title.strip():
            return False
            
        title_lower = title.lower().strip()
        
        # Check for exhibition indicators
        if any(indicator in title_lower for indicator in ValidationUtils.EXHIBITION_INDICATORS):
            return False
            
        return True
    
    @staticmethod
    def is_valid_image_size(width: int, height: int) -> bool:
        """Check if image dimensions are valid"""
        return width >= ValidationUtils.MIN_IMAGE_SIZE and height >= ValidationUtils.MIN_IMAGE_SIZE
    
    @staticmethod
    def validate_metadata(metadata: Dict[str, Any]) -> bool:
        """Validate AI-extracted metadata to ensure quality"""
        title = metadata.get('title', '')
        artist = metadata.get('artist', '')
        material = metadata.get('material', '')
        
        # Check if we have at least one valid field
        has_valid_title = ValidationUtils.is_valid_title(title)
        has_valid_artist = ValidationUtils.is_valid_artist(artist)
        has_valid_material = ValidationUtils.is_valid_material(material)
        
        # If all fields are empty or invalid, it's not useful
        if not (has_valid_title or has_valid_artist or has_valid_material):
            return False
            
        return True
    
    @staticmethod
    def clean_artist(artist: str) -> str:
        """Clean and normalize artist name"""
        if not artist:
            return ''
            
        # Remove common prefixes/suffixes
        artist = re.sub(r'^(artist|by|by\s+)', '', artist, flags=re.IGNORECASE)
        artist = re.sub(r'(\s+artist|\s+by)$', '', artist, flags=re.IGNORECASE)
        
        # Clean up whitespace
        artist = ' '.join(artist.split())
        
        return artist.strip()
    
    @staticmethod
    def clean_material(material: str) -> str:
        """Clean and normalize material description"""
        if not material:
            return ''
            
        # Remove common prefixes
        material = re.sub(r'^(medium|material|on\s+)', '', material, flags=re.IGNORECASE)
        
        # Clean up whitespace
        material = ' '.join(material.split())
        
        return material.strip()
    
    @staticmethod
    def clean_title(title: str) -> str:
        """Clean and normalize artwork title"""
        if not title:
            return ''
            
        # Remove common prefixes
        title = re.sub(r'^(title|work|artwork|piece|piece\s+by)\.?\s*', '', title, flags=re.IGNORECASE)
        
        # Clean up whitespace
        title = ' '.join(title.split())
        
        return title.strip()
    
    @staticmethod
    def calculate_confidence(metadata: Dict[str, Any]) -> float:
        """Calculate confidence score based on data quality"""
        base_confidence = metadata.get('confidence', 0.0)
        
        # Count valid fields
        valid_fields = 0
        if ValidationUtils.is_valid_title(metadata.get('title', '')):
            valid_fields += 1
        if ValidationUtils.is_valid_artist(metadata.get('artist', '')):
            valid_fields += 1
        if ValidationUtils.is_valid_material(metadata.get('material', '')):
            valid_fields += 1
        if metadata.get('year') and str(metadata.get('year')).strip():
            valid_fields += 1
        
        # Adjust confidence based on valid fields
        if valid_fields == 0:
            return 0.0
        elif valid_fields == 1:
            return max(0.0, base_confidence - 0.3)
        elif valid_fields == 2:
            return max(0.0, base_confidence - 0.1)
        else:
            return min(1.0, base_confidence)
    
    @staticmethod
    def is_artwork_image(filename: str, alt_text: str = '', css_classes: str = '') -> bool:
        """Check if an image is likely to be an artwork"""
        # Convert to lowercase for comparison
        filename_lower = filename.lower()
        alt_lower = alt_text.lower()
        classes_lower = css_classes.lower()
        
        # Skip obvious non-artwork images
        skip_patterns = [
            'logo', 'icon', 'banner', 'header', 'footer', 'nav',
            'social', 'facebook', 'twitter', 'instagram', 'linkedin',
            'button', 'arrow', 'close', 'menu', 'search', 'cart',
            'profile', 'avatar', 'thumbnail', 'placeholder'
        ]
        
        for pattern in skip_patterns:
            if (pattern in filename_lower or 
                pattern in alt_lower or 
                pattern in classes_lower):
                return False
        
        # Look for artwork indicators
        artwork_patterns = [
            'artwork', 'painting', 'sculpture', 'drawing', 'photograph',
            'exhibition', 'gallery', 'collection', 'artist', 'work',
            'piece', 'art', 'canvas', 'print', 'edition'
        ]
        
        for pattern in artwork_patterns:
            if (pattern in filename_lower or 
                pattern in alt_lower or 
                pattern in classes_lower):
                return True
        
        # If no clear indicators, assume it might be artwork
        return True
    
    @staticmethod
    def parse_dimensions(text: str) -> Optional[Dict[str, float]]:
        """Parse dimensions from text like '24 x 36 inches' or '60 x 90 cm'"""
        if not text:
            return None
            
        # Common dimension patterns
        patterns = [
            r'(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:inches?|in|"|cm|centimeters?)',
            r'(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)',
            r'(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:w|width)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:h|height)'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                try:
                    width = float(match.group(1))
                    height = float(match.group(2))
                    
                    # Convert to inches if in cm
                    if 'cm' in text.lower():
                        width = width / 2.54
                        height = height / 2.54
                    
                    return {'width': width, 'height': height}
                except (ValueError, IndexError):
                    continue
        
        return None
    
    @staticmethod
    def classify_url_content(url: str) -> str:
        """Classify URL content type based on path and keywords"""
        from urllib.parse import urlparse
        
        url_lower = url.lower()
        path = urlparse(url).path.lower()
        query = urlparse(url).query.lower()
        
        # High-priority content patterns
        high_priority_patterns = [
            'collection', 'collections', 'inventory', 'artists', 'artist',
            'works', 'artwork', 'artworks', 'current', 'exhibitions'
        ]
        
        # Medium-priority content patterns
        medium_priority_patterns = [
            'exhibition', 'show', 'shows', 'gallery', 'gallery-',
            'on-view', 'now-on-view', 'current-exhibition'
        ]
        
        # Check for high-priority content
        if any(keyword in path for keyword in high_priority_patterns):
            # Skip search results and filters
            if not any(skip in path for skip in ['search', 'filter', 'browse', 'category']):
                return 'inventory'
        
        # Check for medium-priority content
        if any(keyword in path for keyword in medium_priority_patterns):
            # Skip past/upcoming exhibitions
            if not any(skip in path for skip in ['past', 'upcoming', 'archive', 'previous']):
                return 'exhibition'
        
        # Check query parameters for content type
        if 'collection' in query or 'inventory' in query:
            return 'inventory'
        if 'exhibition' in query or 'show' in query:
            return 'exhibition'
        
        return 'generic'
