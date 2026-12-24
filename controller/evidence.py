"""Validate a native immutable manifest again at the point of use."""
from hashlib import sha256
from pathlib import Path

from hub import collaboration, deliveries
from hub.store import Problem
from . import media


def digest_file(root, name):
    with media.opened(root, Path(name)) as f:
        return media.checksum(f)


def verify(store, cfg, card, pin, *, image=None, model=False):
    space, uid = card["space"], card["id"]
    root = collaboration.root_for(cfg,space)
    records, _ = deliveries.submissions(root,space)
    rows = (records or {}).get(uid,[])
    try:
        if root.resolve() != root or not rows:
            raise ValueError()
        for row in reversed(rows):
            item = deliveries.receipt(space,row)
            if not item or item["pin"] != pin:
                continue
            if not deliveries.freeze(store,space,uid,row,item):
                raise ValueError()
            if image is not None:
                # The client selects only an ordinal within a registered manifest.
                if type(image) is not int or image < 0:
                    raise ValueError()
                name = (list(row["files"]) if model else row.get("evidence", list(row["files"])))[image]
                path = media.relative(name,root,model=model)
                if not path or str(path) != name or path.suffix.lower() not in ({".glb"} if model else media.RASTER):
                    raise ValueError()
                if model:
                    return media.model_file(root,path,row["files"][name])
                mime,data = media.local_file(root,path)
                if sha256(data).hexdigest() != row["files"][name]:
                    raise ValueError()
                return mime,data
            if row is not rows[-1] or item["retired"] or card.get("conflict"):
                raise ValueError()
            for name,digest in row["files"].items():
                if digest_file(root,name) != digest:
                    raise ValueError()
            return row
        raise ValueError()
    except (OSError,ValueError,KeyError,IndexError):
        raise Problem(409, "The delivery has changed or its evidence is incomplete. Please submit a new version in the project’s workbench") from None
