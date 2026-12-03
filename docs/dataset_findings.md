# Dataset inspection and association decision

The initial inspection used PyMuPDF to enumerate and extract text and embedded-image geometry from every page, rendered every page at 144 DPI, and used zxing-cpp to decode the rendered images. The complete machine-readable inventory is in `dataset_inspection.json`; the inspection is reproducible with `scripts/inspect_dataset.py` and `DATASET_DIR` set.

* 200 PDFs; 578 pages. Page counts: 31 have two pages, 160 have three, and nine have four.
* Every PDF has one decoded QR, on its final page, and one embedded image on its first page.
* The documents are individual object profiles, rather than compilations of several artifacts. Page one has a museum collection profile, an object identifier, title, picture, and labeled fields; additional pages contain catalogue text. The final page is a QR guide with the object's title and identifier.
* All 200 decoded QR payloads contain the identifier used in the corresponding filename. A visual inspection of the Shah Jahan QR page also confirms that its ID appears beside the QR. Payload URLs point to an internal address and must never be visited by this application.

## Association strategy

Treat each PDF as one artifact. Confirm that the decoded QR payload's final path component, the identifier printed on the first and last pages, and the filename identifier agree. Use the first-page embedded image as the object picture. Extract the QR from its page by its image bounding box; render a crop if needed. Any mismatch, missing or multiple QR, or missing/multiple candidate pictures is marked for manual review rather than silently guessing. `data/qr_overrides.json` may resolve a reviewed mapping. This strategy is specific to the observed collection layout; new datasets require renewed inspection.
