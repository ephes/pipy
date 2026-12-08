"""Pi durable's coding tools (DE33), ported from Pi durable 1.5.0.

Pin ``f9a26365``, ``packages/durable/src/tools`` and ``src/images``. The
tools are an opt-in extension, as in Pi, where nothing installs
``createCodingTools`` automatically; pipy's ordinary ``read``, ``write``,
``edit`` and ``bash`` (``native/tools``) stay the ordinary loop's tools and
the durable product's built-in catalog. DE33a adds the image semantics
(``image``, ``image_processor``, ``exif``, ``pillow_images``,
``read_image``), DE33b the edit core (``edit_diff``, ``edit``); the tools
themselves follow in DE33c–g.
"""
