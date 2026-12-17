"""Recipes: a complete look (LUT, strength, exposure, white balance, halation, bloom,
grain, vignette, border) saved under one name. One recipe is the favourite: automatic
runs use it with all its settings, and the editors start from it."""
from . import db, look, luts


class RecipeError(ValueError):
    pass


def from_old_favourite(lut, params):
    """0.5/0.6 favourite -> recipe settings with the same result: the old favourite had no
    strength and used the LUT's saved default, so that default is written into the recipe."""
    s = look.clean(dict(params or {}, lut=lut))
    if lut:
        s["strength"] = luts.default_strength(lut)
    return s


def _name(name):
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise RecipeError("Give the recipe a name")
    return name


def _unique(name, skip=None):
    taken = {r["name"].lower() for r in db.list_recipes() if r["id"] != skip}
    if name.lower() not in taken:
        return name
    i = 2
    while f"{name} {i}".lower() in taken:
        i += 1
    return f"{name} {i}"


def lut_exists(lut_id):
    if not lut_id:
        return True
    try:
        luts.load(lut_id)
        return True
    except Exception:
        return False


def favorite_id():
    return db.get_setting("favorite_recipe")


def list_all():
    fav = favorite_id()
    out = []
    for r in db.list_recipes():
        r["favorite"] = r["id"] == fav
        r["lut_missing"] = not lut_exists(r["settings"].get("lut"))
        r["summary"] = look.summary(look.clean(r["settings"]))
        out.append(r)
    return out


def get(rid):
    r = db.get_recipe(rid)
    if not r:
        raise RecipeError("Unknown recipe")
    return r


def create(name, settings):
    s = look.clean(settings)
    if s["lut"] and s["strength"] is None:
        s["strength"] = luts.default_strength(s["lut"])
    rid = db.add_recipe(_unique(_name(name)), s)
    if not favorite_id():
        set_favorite(rid)
    return get(rid)


def update(rid, name=None, settings=None):
    get(rid)
    if name is not None:
        name = _name(name)
        if any(r["name"].lower() == name.lower() and r["id"] != rid for r in db.list_recipes()):
            raise RecipeError(f"There is already a recipe called '{name}'")
    s = None
    if settings is not None:
        s = look.clean(settings)
        if s["lut"] and s["strength"] is None:
            s["strength"] = luts.default_strength(s["lut"])
    db.update_recipe(rid, name, s)
    if rid == favorite_id():
        _mirror_favourite()
    return get(rid)


def duplicate(rid):
    r = get(rid)
    return create(_unique(r["name"] + " copy"), r["settings"])


def delete(rid):
    r = get(rid)
    if rid == favorite_id():
        raise RecipeError(f"'{r['name']}' is the favourite. Make another recipe the favourite first.")
    db.delete_recipe(rid)
    return r


def set_favorite(rid):
    get(rid)
    db.set_setting("favorite_recipe", rid)
    _mirror_favourite()


def _mirror_favourite():
    """Keep the old favourite settings in step, so going back to 0.5/0.6 keeps a sensible
    favourite (LUT, exposure, white balance, grain, vignette)."""
    r = db.get_recipe(favorite_id())
    if r:
        s = look.clean(r["settings"])
        db.set_setting("favorite_lut", s["lut"])
        p = look.legacy_params(s)
        p.pop("strength", None)
        db.set_setting("favorite_params", p)


def favorite():
    """The favourite recipe (with complete settings) or None."""
    rid = favorite_id()
    r = db.get_recipe(rid) if rid else None
    if r:
        r["settings"] = look.clean(r["settings"])
    return r


def using_lut(lut_id):
    """Recipes that use this LUT (to warn before it is deleted)."""
    return [r for r in db.list_recipes() if r["settings"].get("lut") == lut_id]
