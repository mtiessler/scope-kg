"""Minimal stand-in for pydantic in the browser demo.

The query pipeline only builds response objects and reads their attributes, so
the demo does not need validation. The test suite checks that the JSON of this
stand-in equals the JSON of the real library.
"""
_MISSING = object()


class _Field:
    def __init__(self, default=_MISSING, default_factory=None, **_):
        self.default, self.factory = default, default_factory


def Field(default=_MISSING, **kw):
    return _Field(default, **kw)


class BaseModel:
    def __init__(self, **values):
        for name in self._names():
            if name in values:
                setattr(self, name, values.pop(name))
                continue
            default = getattr(type(self), name, _MISSING)
            if isinstance(default, _Field):
                default = default.factory() if default.factory else default.default
            if default is _MISSING:
                raise TypeError(f"{type(self).__name__}: missing {name}")
            setattr(self, name, default)

    @classmethod
    def _names(cls):
        return [n for c in reversed(cls.__mro__) for n in c.__dict__.get("__annotations__", {})]

    def model_dump(self):
        def plain(v):
            if isinstance(v, BaseModel):
                return {n: plain(getattr(v, n)) for n in v._names()}
            if isinstance(v, dict):
                return {k: plain(x) for k, x in v.items()}
            return [plain(x) for x in v] if isinstance(v, (list, tuple)) else v
        return plain(self)
