# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [2.0.0] - 2026-04-16

### Added
- Auto POI search on startup - no need to run separate scripts
- Smart keyword simplification for better POI matching
- API rate limiting protection (150ms delay between requests)
- Debug logging for POI search results

### Changed
- Combined pv.py and annotator.py into single workflow
- Improved keyword matching: removes company suffixes (有限公司, 股份, etc.)
- Optimized README for better readability

### Fixed
- API rate limit exceeded error (CUQPS_HAS_EXCEEDED_THE_LIMIT)
- Missing coordinates for companies with complex names
- Path issues when loading .env file

## [1.0.0] - 2026-04-15

### Added
- Initial release
- Multi-map source support (Amap, Baidu, Tianditu)
- POI automatic coordinate search
- Smart coordinate correction algorithm
- Interactive annotation tool (GUI)
- Batch processing with concurrent downloads
- Excel report export
- Auto failover between map sources
- Resume from breakpoint
- Image quality detection

### Features
- Enterprise coordinate cache management
- Corrected coordinates persistence
- Concurrent tile downloads
- Auto retry mechanism
- Progress save and restore
