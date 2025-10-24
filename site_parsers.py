"""
Site-specific parsers for different types of art websites
"""
import re
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

class SiteParserConfig:
    """Configuration for site-specific parsing strategies"""
    
    def __init__(self):
        self.site_configs = {
            # Museum sites
            'museum': {
                'patterns': ['moma.org', 'metmuseum.org', 'guggenheim.org', 'tate.org.uk', 'louvre.fr', 'prado.es'],
                'image_selectors': [
                    'img[src*="collection"]', 'img[src*="artwork"]', 'img[src*="object"]',
                    '.artwork-image', '.collection-image', '.object-image'
                ],
                'metadata_selectors': {
                    'title': ['.artwork-title', '.object-title', '.collection-title', 'h1', 'h2'],
                    'artist': ['.artist-name', '.creator', '.maker', '.artist'],
                    'material': ['.medium', '.material', '.technique'],
                    'dimensions': ['.dimensions', '.size', '.measurements'],
                    'year': ['.date', '.year', '.created']
                },
                'content_priorities': {
                    'collection': 3,
                    'highlights': 3,
                    'featured': 3,
                    'search': 2,
                    'exhibition': 2
                }
            },
            
            # Gallery sites
            'gallery': {
                'patterns': ['gallery', 'gallery.com', 'gallery.net', 'gallery.org', '56henry.nyc'],
                'image_selectors': [
                    'img[src*="artwork"]', 'img[src*="work"]', 'img[src*="piece"]',
                    '.artwork-image', '.work-image', '.piece-image', '.gallery-image',
                    'img[srcset*="sanity.io"]', 'img[srcset*="production"]',  # 56henry specific
                    '.featured_image img', '.work_thumb img', '.exhibit_thumb img'  # 56henry specific
                ],
                'metadata_selectors': {
                    'title': ['.artwork-title', '.work-title', '.piece-title', 'h1', 'h2', 'h2 em'],
                    'artist': ['.artist-name', '.artist', '.creator', 'h2 br'],
                    'material': ['.medium', '.material', '.technique'],
                    'dimensions': ['.dimensions', '.size', '.measurements'],
                    'year': ['.date', '.year', '.created', 'time']
                },
                'content_priorities': {
                    'inventory': 3,
                    'artists': 3,
                    'current': 2,
                    'exhibition': 2,
                    'show': 2,
                    'exhibitions': 2
                }
            },
            
            # Artist portfolio sites
            'artist': {
                'patterns': ['artist', 'portfolio', 'studio'],
                'image_selectors': [
                    'img[src*="work"]', 'img[src*="piece"]', 'img[src*="art"]',
                    '.work-image', '.piece-image', '.art-image', '.portfolio-image'
                ],
                'metadata_selectors': {
                    'title': ['.work-title', '.piece-title', '.art-title', 'h1', 'h2'],
                    'artist': ['.artist-name', '.name', 'h1'],
                    'material': ['.medium', '.material', '.technique'],
                    'dimensions': ['.dimensions', '.size', '.measurements'],
                    'year': ['.date', '.year', '.created']
                },
                'content_priorities': {
                    'works': 3,
                    'portfolio': 3,
                    'gallery': 3,
                    'about': 1,
                    'contact': 1
                }
            },
            
            # Auction house sites
            'auction': {
                'patterns': ['sothebys.com', 'christies.com', 'phillips.com', 'bonhams.com', 'auction'],
                'image_selectors': [
                    'img[src*="lot"]', 'img[src*="catalog"]', 'img[src*="sale"]',
                    '.lot-image', '.catalog-image', '.sale-image'
                ],
                'metadata_selectors': {
                    'title': ['.lot-title', '.catalog-title', '.sale-title', 'h1', 'h2'],
                    'artist': ['.artist-name', '.creator', '.maker', '.artist'],
                    'material': ['.medium', '.material', '.technique'],
                    'dimensions': ['.dimensions', '.size', '.measurements'],
                    'year': ['.date', '.year', '.created']
                },
                'content_priorities': {
                    'catalog': 3,
                    'lot': 3,
                    'sale': 3,
                    'upcoming': 2,
                    'past': 1
                }
            },
            
            # Art fair sites
            'artfair': {
                'patterns': ['frieze', 'artbasel', 'armory', 'artfair', 'biennial', 'triennial'],
                'image_selectors': [
                    'img[src*="booth"]', 'img[src*="exhibitor"]', 'img[src*="work"]',
                    '.booth-image', '.exhibitor-image', '.work-image'
                ],
                'metadata_selectors': {
                    'title': ['.work-title', '.piece-title', '.art-title', 'h1', 'h2'],
                    'artist': ['.artist-name', '.creator', '.maker'],
                    'material': ['.medium', '.material', '.technique'],
                    'dimensions': ['.dimensions', '.size', '.measurements'],
                    'year': ['.date', '.year', '.created']
                },
                'content_priorities': {
                    'booth': 3,
                    'exhibitor': 3,
                    'work': 3,
                    'gallery': 2,
                    'about': 1
                }
            }
        }
    
    def get_site_type(self, url: str) -> str:
        """Determine site type based on URL"""
        domain = urlparse(url).netloc.lower()
        
        for site_type, config in self.site_configs.items():
            for pattern in config['patterns']:
                if pattern in domain:
                    return site_type
        
        # Default classification based on URL patterns
        if any(keyword in url.lower() for keyword in ['museum', 'gallery', 'collection']):
            return 'museum'
        elif any(keyword in url.lower() for keyword in ['gallery', 'exhibition', 'show']):
            return 'gallery'
        elif any(keyword in url.lower() for keyword in ['artist', 'portfolio', 'studio']):
            return 'artist'
        elif any(keyword in url.lower() for keyword in ['auction', 'sale', 'lot', 'catalog']):
            return 'auction'
        elif any(keyword in url.lower() for keyword in ['fair', 'biennial', 'triennial', 'booth']):
            return 'artfair'
        
        return 'generic'
    
    def get_config(self, url: str) -> Dict[str, Any]:
        """Get configuration for a specific site"""
        site_type = self.get_site_type(url)
        return self.site_configs.get(site_type, self.site_configs['gallery'])
    
    def get_image_selectors(self, url: str) -> List[str]:
        """Get image selectors for a specific site"""
        config = self.get_config(url)
        return config.get('image_selectors', [])
    
    def get_metadata_selectors(self, url: str) -> Dict[str, List[str]]:
        """Get metadata selectors for a specific site"""
        config = self.get_config(url)
        return config.get('metadata_selectors', {})
    
    def get_content_priorities(self, url: str) -> Dict[str, int]:
        """Get content priorities for a specific site"""
        config = self.get_config(url)
        return config.get('content_priorities', {})

class UniversalArtworkExtractor:
    """Universal artwork metadata extractor for different site types"""
    
    def __init__(self):
        self.site_config = SiteParserConfig()
    
    def extract_metadata_from_element(self, element, url: str) -> Dict[str, Any]:
        """Extract metadata from HTML element using site-specific selectors"""
        metadata = {}
        selectors = self.site_config.get_metadata_selectors(url)
        
        for field, selector_list in selectors.items():
            for selector in selector_list:
                try:
                    found_element = element.select_one(selector)
                    if found_element and found_element.get_text(strip=True):
                        metadata[field] = found_element.get_text(strip=True)
                        break
                except Exception:
                    continue
        
        return metadata
    
    def is_artwork_image(self, img_element, url: str) -> bool:
        """Check if image is likely an artwork using site-specific patterns"""
        src = img_element.get('src', '').lower()
        srcset = img_element.get('srcset', '').lower()
        alt = img_element.get('alt', '').lower()
        class_list = ' '.join(img_element.get('class', [])).lower()
        
        # Get site-specific patterns
        site_type = self.site_config.get_site_type(url)
        
        # Common artwork indicators
        artwork_indicators = [
            'artwork', 'work', 'piece', 'painting', 'sculpture', 'photograph',
            'drawing', 'print', 'installation', 'collection', 'object'
        ]
        
        # Check if any indicator is present
        text_to_check = f"{src} {srcset} {alt} {class_list}"
        if any(indicator in text_to_check for indicator in artwork_indicators):
            return True
        
        # Site-specific checks
        if site_type == 'museum':
            return any(keyword in text_to_check for keyword in ['collection', 'object', 'artwork'])
        elif site_type == 'gallery':
            # Special handling for 56henry.nyc
            if '56henry' in url.lower():
                # Check for Sanity.io CDN images (common for 56henry)
                if 'sanity.io' in text_to_check or 'production' in text_to_check:
                    return True
                # Check for specific 56henry classes
                if any(cls in class_list for cls in ['featured_image', 'work_thumb', 'exhibit_thumb']):
                    return True
                # Check for exhibition-related images
                if any(keyword in text_to_check for keyword in ['exhibition', 'show', 'featured']):
                    return True
            return any(keyword in text_to_check for keyword in ['artwork', 'work', 'piece', 'inventory'])
        elif site_type == 'artist':
            return any(keyword in text_to_check for keyword in ['work', 'piece', 'art', 'portfolio'])
        elif site_type == 'auction':
            return any(keyword in text_to_check for keyword in ['lot', 'catalog', 'sale'])
        elif site_type == 'artfair':
            return any(keyword in text_to_check for keyword in ['booth', 'exhibitor', 'work'])
        
        return False
    
    def extract_dimensions_from_text(self, text: str) -> Optional[Dict[str, float]]:
        """Extract dimensions from text with universal patterns"""
        if not text:
            return None
        
        # Common dimension patterns
        patterns = [
            r'(\d+(?:\.\d+)?)\s*(?:x|×|×)\s*(\d+(?:\.\d+)?)\s*(?:inches?|in|cm|centimeters?)',
            r'(\d+(?:\.\d+)?)\s*(?:x|×|×)\s*(\d+(?:\.\d+)?)\s*(?:framed)?',
            r'(\d+(?:\.\d+)?)\s*(?:x|×|×)\s*(\d+(?:\.\d+)?)'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                try:
                    width = float(match.group(1))
                    height = float(match.group(2))
                    
                    # Convert to centimeters if needed
                    if 'inch' in text.lower() or 'in' in text.lower():
                        width *= 2.54
                        height *= 2.54
                    
                    return {'width': width, 'height': height}
                except ValueError:
                    continue
        
        return None
    
    def extract_year_from_text(self, text: str) -> Optional[int]:
        """Extract year from text with universal patterns"""
        if not text:
            return None
        
        # Look for 4-digit years
        year_patterns = [
            r'\b(19\d{2}|20\d{2})\b',  # 1900-2099
            r'\b(19\d{2}|20\d{2})\s*$'  # Year at end of line
        ]
        
        for pattern in year_patterns:
            match = re.search(pattern, text)
            if match:
                try:
                    year = int(match.group(1))
                    if 1900 <= year <= 2030:  # Reasonable year range
                        return year
                except ValueError:
                    continue
        
        return None

# Global instances
site_parser_config = SiteParserConfig()
universal_extractor = UniversalArtworkExtractor()
