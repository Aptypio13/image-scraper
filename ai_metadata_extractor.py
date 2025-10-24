"""
AI-powered metadata extraction using OpenAI API
"""
import asyncio
import logging
import json
import re
from typing import Dict, Any, Optional, List
from openai import AsyncOpenAI
from config import config
from validation_utils import ValidationUtils

logger = logging.getLogger(__name__)

class AIMetadataExtractor:
    """AI-powered metadata extraction service using OpenAI API"""
    
    def __init__(self):
        self.client = None
        self.enabled = False
        
    async def initialize(self):
        """Initialize the OpenAI client"""
        if not config.ai.openai_api_key:
            logger.warning("OpenAI API key not provided. AI metadata extraction disabled.")
            return
            
        try:
            self.client = AsyncOpenAI(api_key=config.ai.openai_api_key)
            self.enabled = True
            logger.info("AI metadata extractor initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize OpenAI client: {e}")
            self.enabled = False
    
    async def extract_metadata(self, image_url: str, page_url: str, 
                             context_text: str, image_metadata: Dict[str, Any]) -> Dict[str, Any]:
        """Extract and normalize metadata using AI"""
        if not self.enabled or not self.client:
            return {}
            
        try:
            # Prepare the prompt
            prompt = self._create_extraction_prompt(image_url, page_url, context_text, image_metadata)
            
            # Call OpenAI API
            response = await self.client.chat.completions.create(
                model=config.ai.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert art curator and metadata specialist. Extract ONLY artwork-specific information (title, artist, material, year, dimensions). CRITICAL: Do NOT extract gallery names, exhibition titles, or generic terms as artist names. Do NOT assign generic materials like 'linen' or 'canvas' without specific evidence. Do NOT use exhibition names as artwork titles. Always respond with valid JSON only."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=config.ai.max_tokens,
                temperature=config.ai.temperature
            )
            
            # Parse the response
            content = response.choices[0].message.content.strip()
            metadata = self._parse_ai_response(content)
            
            logger.debug(f"AI extracted metadata: {metadata}")
            return metadata
            
        except Exception as e:
            logger.error(f"AI metadata extraction failed: {e}")
            return {}
    
    def _create_extraction_prompt(self, image_url: str, page_url: str, 
                                context_text: str, image_metadata: Dict[str, Any]) -> str:
        """Create a prompt for AI metadata extraction"""
        
        # Clean and truncate context text - focus only on artwork-specific information
        context_text = context_text[:1500] if context_text else ""
        
        # Extract only the most relevant metadata fields
        alt_text = image_metadata.get('alt_text', '')[:500] if image_metadata.get('alt_text') else ''
        title = image_metadata.get('title', '')[:500] if image_metadata.get('title') else ''
        
        prompt = f"""
You are an expert art curator analyzing artwork metadata. Extract ONLY artwork-specific information from the provided data.

SOURCE INFORMATION:
- Image URL: {image_url}
- Page URL: {page_url}
- Alt Text: {alt_text}
- Title: {title}
- Context: {context_text}

Return ONLY a valid JSON object with these exact fields:

{{
    "title": "string (artwork title only, empty if not found)",
    "artist": "string (artist name only, empty if not found)", 
    "material": "string (medium/material only, empty if not found)",
    "year": "integer (creation year, null if not found)",
    "dimensions": "string (dimensions in original format, empty if not found)",
    "confidence": "float (0.0-1.0, overall confidence in extraction)"
}}

STRICT EXTRACTION RULES:

1. TITLE: 
   - Extract ONLY the actual artwork title
   - If no clear artwork title exists, return empty string
   - NEVER use exhibition names, gallery names, or generic descriptions
   - Examples: "Untitled", "Blue Composition", "Portrait #3"
   - Avoid: "Current Exhibition", "Gallery Show", "Untitled Work by Artist"

2. ARTIST:
   - Extract ONLY the artist's real name (first and last name)
   - Must be a recognizable artist name, not random words
   - NEVER use gallery names, exhibition titles, or generic terms
   - Examples: "John Smith", "Maria Garcia", "David Wilson"
   - Avoid: "Kung Fu", "Big Peep", "Liquors Sally", "Gallery Name"

3. MATERIAL:
   - Extract ONLY the actual medium/material used
   - Be specific: "oil on canvas", "acrylic on linen", "watercolor on paper"
   - If uncertain, return empty string rather than guessing
   - NEVER default to generic materials like "linen" or "canvas" without evidence

4. YEAR:
   - Extract ONLY the artwork creation year (4-digit number)
   - NOT exhibition dates, gallery opening dates, or other years
   - If uncertain, return null

5. DIMENSIONS:
   - Extract size information in original format
   - Examples: "24 x 36 inches", "60 x 80 cm", "12 x 16 in"
   - If not clearly stated, return empty string

6. CONFIDENCE:
   - Rate 0.0-1.0 based on clarity and completeness of artwork information
   - Low confidence (0.0-0.3) if information is unclear or missing
   - High confidence (0.7-1.0) only if all fields are clearly identifiable

VALIDATION RULES:
- If artist name sounds like a gallery, exhibition, or random words, return empty string
- If material is generic without specific evidence, return empty string  
- If title is clearly an exhibition name or gallery description, return empty string
- Only return high confidence if you're certain about the information

Return only the JSON object, no other text.
"""
        return prompt
    
    def _parse_ai_response(self, content: str) -> Dict[str, Any]:
        """Parse AI response and extract metadata"""
        try:
            # Clean the response - remove any markdown formatting
            content = content.strip()
            if content.startswith('```json'):
                content = content[7:]
            if content.endswith('```'):
                content = content[:-3]
            content = content.strip()
            
            # Parse JSON
            metadata = json.loads(content)
            
            # Validate and normalize the response
            normalized = {
                'title': self._clean_title(str(metadata.get('title', '')).strip()),
                'artist': self._clean_artist(str(metadata.get('artist', '')).strip()),
                'material': self._clean_material(str(metadata.get('material', '')).strip()),
                'year': self._normalize_year(metadata.get('year')),
                'dimensions': str(metadata.get('dimensions', '')).strip(),
                'confidence': float(metadata.get('confidence', 0.0))
            }
            
            # Clean up empty strings
            for key in ['title', 'artist', 'material', 'dimensions']:
                if normalized[key] == '':
                    normalized[key] = ''
                elif normalized[key] == 'null':
                    normalized[key] = ''
            
            # Adjust confidence based on quality of extracted data
            normalized['confidence'] = self._adjust_confidence(normalized)
                    
            return normalized
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse AI response as JSON: {e}")
            logger.debug(f"Raw response: {content}")
            return {}
        except Exception as e:
            logger.error(f"Error parsing AI response: {e}")
            return {}
    
    def _normalize_year(self, year) -> Optional[int]:
        """Normalize year to integer or None"""
        if year is None:
            return None
        try:
            year_int = int(year)
            if 1800 <= year_int <= 2030:  # Reasonable range
                return year_int
        except (ValueError, TypeError):
            pass
        return None
    
    def _clean_title(self, title: str) -> str:
        """Clean and normalize artwork title"""
        if not title or title.lower() in ['', 'null', 'none', 'untitled']:
            return ''
        
        # Remove common exhibition/gallery prefixes
        title = re.sub(r'^(exhibition|show|gallery|current|upcoming|on view|opening|closing)\s*[-:]\s*', '', title, flags=re.IGNORECASE)
        
        # Remove common suffixes that indicate exhibition info
        title = re.sub(r'\s*[-:]\s*(exhibition|show|gallery|current|upcoming|on view|opening|closing).*$', '', title, flags=re.IGNORECASE)
        
        # Remove year patterns that might be exhibition dates
        title = re.sub(r'\s*\d{4}\s*[-–]\s*\d{4}.*$', '', title)  # Date ranges
        title = re.sub(r'\s*\d{1,2}\s*[-–]\s*\d{1,2}\s*[-–]\s*\d{4}.*$', '', title)  # Full dates
        
        # Remove common gallery/exhibition text
        title = re.sub(r'\s*(gallery|museum|institution|exhibition|show|current|upcoming|on view|opening|closing|through|until|henry|street|avenue|boulevard|road|frieze|london|basel|miami|paris|armory).*$', '', title, flags=re.IGNORECASE)
        
        # Clean up extra whitespace and punctuation
        title = re.sub(r'\s+', ' ', title).strip()
        title = re.sub(r'^[-:,\s]+|[-:,\s]+$', '', title)  # Remove leading/trailing punctuation
        
        # If title is too long or contains too many words, it's probably not a clean artwork title
        if len(title) > 100 or len(title.split()) > 10:
            return ''
        
        return title
    
    def _clean_artist(self, artist: str) -> str:
        """Clean and normalize artist name"""
        return ValidationUtils.clean_artist(artist)
    
    def _clean_material(self, material: str) -> str:
        """Clean and validate material/medium information"""
        return ValidationUtils.clean_material(material)
    
    def _adjust_confidence(self, metadata: Dict[str, Any]) -> float:
        """Adjust confidence based on quality and completeness of extracted data"""
        return ValidationUtils.calculate_confidence(metadata)
    
    async def extract_artist_from_text(self, text: str) -> Dict[str, Any]:
        """Extract artist information from text using AI"""
        if not self.enabled or not self.client:
            return {'artist': '', 'confidence': 0.0}
            
        try:
            prompt = f"""
Extract the artist name from this text. Return ONLY a JSON object with these fields:
{{
    "artist": "string (artist name, empty if not found)",
    "confidence": "float (0.0-1.0, confidence in extraction)"
}}

Text: {text[:1000]}

Rules:
- Extract only the artist's name (first and last name)
- Do not include gallery names, exhibition titles, or other information
- If no clear artist name is found, return empty string
- Assess confidence based on clarity of the artist name

Return only the JSON object.
"""
            
            response = await self.client.chat.completions.create(
                model=config.ai.model,
                messages=[
                    {
                        "role": "system", 
                        "content": "You are an expert at extracting artist names from text. Always respond with valid JSON only."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                max_tokens=100,
                temperature=0.1
            )
            
            content = response.choices[0].message.content.strip()
            result = json.loads(content)
            
            return {
                'artist': str(result.get('artist', '')).strip(),
                'confidence': float(result.get('confidence', 0.0))
            }
            
        except Exception as e:
            logger.error(f"AI artist extraction failed: {e}")
            return {'artist': '', 'confidence': 0.0}
    
    async def normalize_metadata(self, metadata: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize and clean metadata using AI"""
        if not self.enabled or not self.client:
            return metadata
            
        try:
            prompt = f"""
Normalize and clean this artwork metadata. Return ONLY a JSON object with these exact fields:
{{
    "title": "string (cleaned title, empty if not found)",
    "artist": "string (cleaned artist name, empty if not found)",
    "material": "string (normalized material, empty if not found)",
    "year": "integer (creation year, null if not found)",
    "confidence": "float (0.0-1.0, overall confidence)"
}}

Current metadata: {json.dumps(metadata, indent=2)}

Normalization rules:
1. Clean and standardize titles (remove extra text, fix formatting)
2. Standardize artist names (proper case, remove titles/prefixes)
3. Normalize materials (standardize terms like "acrylic on canvas")
4. Extract and validate years
5. Remove any gallery/exhibition information from artwork fields
6. Assess overall confidence

Return only the JSON object.
"""
            
            response = await self.client.chat.completions.create(
                model=config.ai.model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert at normalizing artwork metadata. Always respond with valid JSON only."
                    },
                    {
                        "role": "user", 
                        "content": prompt
                    }
                ],
                max_tokens=300,
                temperature=0.1
            )
            
            content = response.choices[0].message.content.strip()
            normalized = json.loads(content)
            
            return {
                'title': str(normalized.get('title', '')).strip(),
                'artist': str(normalized.get('artist', '')).strip(),
                'material': str(normalized.get('material', '')).strip(),
                'year': self._normalize_year(normalized.get('year')),
                'confidence': float(normalized.get('confidence', 0.0))
            }
            
        except Exception as e:
            logger.error(f"AI metadata normalization failed: {e}")
            return metadata

# Global instance
ai_extractor = AIMetadataExtractor()
