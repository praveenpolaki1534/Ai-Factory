"""Source analysis of an existing application (P5, 15 §5.1-5.2): detection, and deterministic
extraction into the AppModel IR (15 §6).

The extractors here read source text only. They never run the imported code, so they work on
any import before a sandbox exists for its stack (the php83-composer and dotnet8 images arrive
with P7). Static facts carry ``confidence`` below 1.0 and ``extractor: static_*``; the runtime
introspection of 15 §5.2 (``artisan route:list``, the Roslyn extractor) will replace them where
it runs, and anything a static reading cannot settle goes to ``known_gaps`` rather than being
guessed.
"""
