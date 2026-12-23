from whitenoise.storage import CompressedManifestStaticFilesStorage


class HashedStaticFiles(CompressedManifestStaticFilesStorage):
    """Hashed file names, including the ones JavaScript modules import from each other."""

    support_js_module_import_aggregation = True
