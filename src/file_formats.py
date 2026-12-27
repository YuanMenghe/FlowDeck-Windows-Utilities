"""Selection filters shared with the actual converters. No UI or OCR imports."""
IMAGES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
SCANS = (".pdf", *IMAGES)
OFFICE = {".pptx":"PowerPoint", ".xlsx":"Excel"}
MERGE_EXTS = (".pdf", ".docx", *OFFICE, *IMAGES)
DOCUMENTS = (".docx", *OFFICE, ".md", ".markdown", ".html", ".htm", *SCANS)
HANDOFF_DOCUMENTS = (*DOCUMENTS, ".txt", ".rtf", ".epub")
