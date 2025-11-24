"""Parser for PrestaShop CQRS domain reference documentation files."""

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .base_parser import BaseParser
from ..config import DOCS_PATH, DOC_TYPES


class DomainReferenceParser(BaseParser):
    """Parser for PrestaShop domain reference documentation.

    Handles CQRS (Command Query Responsibility Segregation) documentation
    that uses Hugo include directives to combine content from partial files.

    Handles:
    - Domain commands (e.g., AddCustomerCommand)
    - Domain queries (e.g., GetCustomerForEditing)
    - Include directive resolution
    - Structured parameter extraction
    """

    # Pattern to match Hugo include directives
    INCLUDE_PATTERN = r'\{\{%\s+include-md\s+"([^"]+)"\s+%\}\}'

    def can_parse(self, file_path: Path, frontmatter: Dict) -> bool:
        """Check if this is a domain reference file.

        Args:
            file_path: Path to the file
            frontmatter: Extracted YAML frontmatter

        Returns:
            True if this is a domain reference file
        """
        path_str = str(file_path)

        # Check if file is in domain references directory
        if "architecture/domain/references" in path_str:
            # Skip _index.md and files in _partials directories
            if file_path.name == "_index.md":
                return False
            if "/_partials/" in path_str:
                return False

            # Check if file contains include directives
            try:
                content = file_path.read_text(encoding="utf-8")
                if re.search(self.INCLUDE_PATTERN, content):
                    return True
            except Exception:
                pass

        return False

    def parse(self, file_path: Path) -> Optional[Dict]:
        """Parse a PrestaShop domain reference file.

        Args:
            file_path: Path to the domain reference file

        Returns:
            Parsed domain reference data or None
        """
        if self.should_skip_file(file_path):
            return None

        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as e:
            print(f"Error reading {file_path}: {e}")
            return None

        # Extract frontmatter
        frontmatter, markdown_content = self.extract_frontmatter(content)

        if not markdown_content:
            return None

        # Extract title
        title = frontmatter.get("title", file_path.stem.replace("-", " ").title())

        # Resolve includes and extract commands/queries
        resolved_content, references = self._resolve_includes(markdown_content, file_path)

        if not references:
            # No references found, skip this file
            return None

        # Get category and subcategory
        category = self.get_category_from_path(file_path, DOCS_PATH)
        subcategory = self.get_subcategory_from_path(file_path, DOCS_PATH)

        # Build relative path
        try:
            relative_path = str(file_path.relative_to(DOCS_PATH))
        except ValueError:
            relative_path = file_path.name

        # Clean title
        clean_title = self.clean_title(title)

        # Determine domain entity (e.g., "customer", "product")
        entity = self._extract_entity_name(file_path, title)

        return {
            "name": file_path.stem,
            "title": clean_title,
            "category": category,
            "subcategory": subcategory,
            "doc_type": DOC_TYPES["reference"],
            "path": relative_path,
            "origin": "",
            "location": "",
            "content": resolved_content,  # Full content with includes resolved
            "version": self.extract_version(frontmatter, markdown_content),
            "metadata": {
                "entity": entity,
                "references": references,  # List of commands/queries
                "total_commands": sum(1 for r in references if r["type"] == "command"),
                "total_queries": sum(1 for r in references if r["type"] == "query"),
            },
        }

    def _resolve_includes(
        self, markdown: str, file_path: Path
    ) -> Tuple[str, List[Dict]]:
        """Resolve Hugo include directives and extract reference data.

        Args:
            markdown: Markdown content with include directives
            file_path: Path to the main file (for resolving relative includes)

        Returns:
            Tuple of (resolved content, list of reference dicts)
        """
        resolved_content = markdown
        references = []

        # Find all include directives
        includes = re.findall(self.INCLUDE_PATTERN, markdown)

        # Current section type (command or query)
        current_section = None

        # Split content into lines to track section headers
        lines = markdown.split("\n")
        line_to_section = {}  # Map line number to section type

        for i, line in enumerate(lines):
            lower_line = line.lower()
            if "command" in lower_line and line.startswith("#"):
                current_section = "command"
            elif "quer" in lower_line and line.startswith("#"):  # Query/Queries
                current_section = "query"
            line_to_section[i] = current_section

        # Process each include
        for include_path in includes:
            # Resolve the include path
            partial_content = self._load_partial(include_path, file_path)

            if partial_content:
                # Extract structured data from partial
                ref_data = self._parse_partial_content(partial_content)

                if ref_data:
                    # Determine if it's a command or query from context
                    # Look for the line where this include appears
                    for i, line in enumerate(lines):
                        if include_path in line:
                            ref_data["type"] = line_to_section.get(i, "command")
                            break

                    references.append(ref_data)

                # Replace include with resolved content
                include_directive = f'{{{{%  include-md "{include_path}" %}}}}'
                resolved_content = resolved_content.replace(
                    include_directive, partial_content
                )

        return resolved_content, references

    def _load_partial(self, include_path: str, file_path: Path) -> Optional[str]:
        """Load content from a partial file.

        Args:
            include_path: Path from include directive
            file_path: Path to the main file

        Returns:
            Content of the partial file or None
        """
        # Hugo include paths can be:
        # 1. Absolute from content root: "content/9/development/..."
        # 2. Relative to current file

        # Try absolute path from DOCS_PATH
        if include_path.startswith("content/"):
            # Remove "content/9/" or "content/8/" prefix
            clean_path = re.sub(r"^content/\d+/", "", include_path)
            partial_path = DOCS_PATH / clean_path
        else:
            # Try relative to current file
            partial_path = file_path.parent / include_path

        # Also try just the filename in _partials directory
        if not partial_path.exists():
            partial_path = file_path.parent / "_partials" / Path(include_path).name

        try:
            if partial_path.exists():
                return partial_path.read_text(encoding="utf-8")
        except Exception as e:
            print(f"Error loading partial {include_path}: {e}")

        return None

    def _parse_partial_content(self, content: str) -> Optional[Dict]:
        """Parse structured data from a partial file.

        Args:
            content: Content of the partial file

        Returns:
            Dictionary with extracted data or None
        """
        lines = content.split("\n")

        if not lines:
            return None

        # First line is usually the class name in backticks
        class_name = ""
        description = ""
        parameters = []
        handler_class = ""
        return_type = ""

        # Extract class name (first line with backticks)
        if lines[0].startswith("`") and lines[0].endswith("`"):
            class_name = lines[0].strip("`")

        # Second line is usually the description (italics)
        if len(lines) > 1 and lines[1].startswith("_"):
            description = lines[1].strip("_").strip()

        # Find the table with command/query details
        in_table = False
        for i, line in enumerate(lines):
            if "constructor parameters" in line.lower():
                # Next few lines might contain the parameters
                # Look for <ul><li> format
                param_match = re.findall(r"<li>`([^`]+)`</li>", " ".join(lines[i:i+5]))
                parameters = param_match

            if "handler class" in line.lower():
                # Extract handler class
                handler_match = re.search(r"`([^`]+Handler[^`]*)`", " ".join(lines[i:i+3]))
                if handler_match:
                    handler_class = handler_match.group(1)

            if "return type" in line.lower():
                # Extract return type
                return_match = re.search(r"`([^`]+)`", " ".join(lines[i:i+3]))
                if return_match:
                    return_type = return_match.group(1)

        # Extract simple name from class (last part after \)
        simple_name = class_name.split("\\")[-1] if class_name else ""

        return {
            "name": simple_name,
            "full_class": class_name,
            "description": description,
            "parameters": parameters,
            "handler": handler_class,
            "return_type": return_type,
            "type": "command",  # Default, will be updated by caller
        }

    def _extract_entity_name(self, file_path: Path, title: str) -> str:
        """Extract entity name from file path or title.

        Args:
            file_path: Path to the file
            title: Document title

        Returns:
            Entity name (e.g., "customer", "product")
        """
        # Try to get from path (e.g., .../customer/index.md -> customer)
        path_parts = file_path.parts
        for i, part in enumerate(path_parts):
            if part == "references" and i + 1 < len(path_parts):
                return path_parts[i + 1]

        # Fallback to title
        # "Customer domain" -> "customer"
        words = title.lower().split()
        if len(words) > 0:
            return words[0]

        return "unknown"
