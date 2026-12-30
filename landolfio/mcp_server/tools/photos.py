"""Let Claude look at the photos of assets."""

from io import BytesIO

from PIL import Image

from inventory.thumbnails import create_thumbnail, render_thumbnail
from mcp_server.tools.assets import NUMBER, get_asset_or_error
from mcp_server.tools.base import ToolError, WithImages, tool

PHOTOS_PER_PAGE = 6
LARGE_SIZE = (1568, 1568)


def read_image(attachment, is_large):
    """The photo as WebP, or None if it cannot be read."""
    try:
        if not is_large and (attachment.thumbnail or create_thumbnail(attachment)):
            with attachment.thumbnail.open("rb") as file:
                return file.read()
        with attachment.attachment.open("rb") as file:
            return render_thumbnail(BytesIO(file.read()), LARGE_SIZE)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


@tool(
    "View photos",
    {
        "number": NUMBER,
        "photo": {
            "type": "integer",
            "description": "View only this photo, larger. The first photo is 1",
        },
        "page": {"type": "integer"},
    },
    ["number"],
    readOnlyHint=True,
)
def view_photos(number, photo=None, page=1):
    """
    Look at the photos of an asset, 6 small ones on a page. View one photo to see the
    details.
    """
    photos = list(enumerate(get_asset_or_error(number).photos, start=1))
    if photo is None:
        start = (max(page, 1) - 1) * PHOTOS_PER_PAGE
        chosen = photos[start : start + PHOTOS_PER_PAGE]
    else:
        chosen = [item for item in photos if item[0] == photo]
        if not chosen:
            raise ToolError(f"There is no photo {photo}, but {len(photos)} photos.")
    images = [read_image(attachment, photo is not None) for _, attachment in chosen]
    return WithImages(
        {
            "count": len(photos),
            "photos": [
                {
                    "photo": position,
                    "added_on": attachment.upload_date,
                    "is_readable": image is not None,
                }
                for (position, attachment), image in zip(chosen, images)
            ],
        },
        [image for image in images if image is not None],
    )
