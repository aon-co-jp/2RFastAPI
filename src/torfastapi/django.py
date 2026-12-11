"""Django project -> FastAPI / RFastAPI compatible code (`2rfastapi django PATH -o OUT`).

Read with the `ast` module (never imported or run): urls.py (path / re_path / include), function views and
View class views, JsonResponse / HttpResponse / render / redirect / Http404, and simple models.py models.
Anything that cannot be translated safely is not guessed: the route answers 501, the original source stays
as a comment, and the reason is listed in MIGRATION.md.
"""
from __future__ import annotations

import ast
import copy
import os
import re
import shutil
from typing import Dict, List, Optional, Tuple

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]
COMPAT = {
    "JsonResponse", "HttpResponse", "HttpResponseBadRequest", "HttpResponseForbidden", "HttpResponseNotFound",
    "HttpResponseGone", "HttpResponseServerError", "HttpResponseNotAllowed", "HttpResponseNotModified",
    "HttpResponseRedirect", "HttpResponsePermanentRedirect", "Http404", "PermissionDenied", "SuspiciousOperation",
    "BadRequest", "ObjectDoesNotExist", "MultipleObjectsReturned", "reverse", "redirect", "render",
    "get_object_or_404", "get_list_or_404", "model_to_dict", "timezone", "forms", "ValidationError", "formset_factory", "modelformset_factory", "modelform_factory", "BaseFormSet", "BaseModelFormSet", "all_valid", "inlineformset_factory", "BaseInlineFormSet", "default_storage", "SuspiciousFileOperation", "cache", "caches", "send_mail", "send_mass_mail", "mail", "BadHeaderError",
}
DEC_METHODS = {"require_POST": ["POST"], "require_GET": ["GET"], "require_safe": ["GET", "HEAD"]}
DEC_GUARD = {"login_required", "permission_required", "user_passes_test", "staff_member_required"}
DEC_DROP = {"cache_page", "never_cache", "gzip_page", "vary_on_headers", "vary_on_cookie", "csrf_protect",
            "ensure_csrf_cookie", "condition", "etag", "last_modified", "xframe_options_exempt",
            "xframe_options_deny", "xframe_options_sameorigin", "cache_control"}
VIEW_BASES = {"View", "TemplateView", "RedirectView"}
REQ_OK = {"query_params", "method", "headers", "cookies", "url", "client", "path_params"}
QS_OK = {"all", "filter", "exclude", "get", "create", "get_or_create", "count", "exists", "first", "last",
         "order_by", "values", "values_list", "update", "delete", "select_related", "prefetch_related"}
QS_BAD = {"annotate", "aggregate", "raw", "extra", "bulk_create",
          "bulk_update", "distinct", "only", "defer", "using", "in_bulk", "iterator", "union", "intersection",
          "difference", "select_for_update", "update_or_create", "latest", "earliest", "dates", "datetimes"}
UNSUP_LOOKUPS = {"iso_week_day", "week", "iso_year", "quarter", "time",
                 "hour", "minute", "second", "search", "contained_by", "overlap",
                 "has_key", "has_keys", "has_any_keys", "trigram_similar", "unaccent"}
LOOKUPS = {"exact", "iexact", "gt", "gte", "lt", "lte", "in", "contains", "icontains", "startswith",
           "istartswith", "endswith", "iendswith", "isnull"}
FIELD_TYPES = {
    "CharField": "String", "SlugField": "String", "EmailField": "String", "URLField": "String",
    "TextField": "Text", "IntegerField": "Integer", "SmallIntegerField": "Integer",
    "PositiveIntegerField": "Integer", "PositiveSmallIntegerField": "Integer", "BigIntegerField": "BigInteger",
    "PositiveBigIntegerField": "BigInteger", "BooleanField": "Boolean", "FloatField": "Float",
    "DecimalField": "Numeric", "DateTimeField": "DateTime", "DateField": "Date", "TimeField": "Time",
    "JSONField": "JSON", "UUIDField": "Uuid", "FileField": "String",
}
STR_FIELDS = {"CharField", "SlugField", "EmailField", "URLField", "TextField"}
CONVERTERS = {"int": ("int", "int"), "str": ("", "str"), "slug": ("slug", "str"), "uuid": ("uuid", "uuid.UUID"),
              "path": ("path", "str")}
RFASTAPI_NOTE = "# RFastAPI is published as GitHub release wheels: https://github.com/aon-co-jp/RFastAPI/releases (pip install <wheel>)\n"


def _expr(s: str) -> ast.expr:
    return ast.parse(s, mode="eval").body


def _const(n):
    return n.value if isinstance(n, ast.Constant) else None


def _kw(call: ast.Call, name: str):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _indent(text: str, n: int = 4) -> str:
    return "\n".join((" " * n + ln) if ln.strip() else ln for ln in text.splitlines())


def _comment(text: str) -> str:
    return "\n".join("# " + ln for ln in text.splitlines())


class Report:
    def __init__(self):
        self.routes = []    # (methods, path, view, ok, reason)
        self.problems = []  # (where, message)
        self.notes = []     # behaviour differences

    def problem(self, where: str, msg: str) -> None:
        if (where, msg) not in self.problems:
            self.problems.append((where, msg))

    def note(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)


# ---- source modules -------------------------------------------------------------------------------

class Module:
    def __init__(self, root: str, dotted: str):
        self.dotted = dotted
        base = os.path.join(root, *dotted.split("."))
        self.path = base + ".py" if os.path.isfile(base + ".py") else os.path.join(base, "__init__.py")
        self.rel = os.path.relpath(self.path, root).replace(os.sep, "/")
        with open(self.path, encoding="utf-8") as fh:
            self.src = fh.read()
        self.tree = ast.parse(self.src)
        self.pkg = dotted.rsplit(".", 1)[0] if "." in dotted else ""
        self.is_pkg = self.path.endswith("__init__.py")
        if self.is_pkg:
            self.pkg = dotted
        self.out = dotted.replace(".", "_")

    def defs(self) -> Dict[str, ast.stmt]:
        return {n.name: n for n in self.tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}

    def resolve(self, level: int, mod: Optional[str]) -> str:
        if not level:
            return mod or ""
        parts = self.pkg.split(".") if self.pkg else []
        if level > 1:
            parts = parts[: len(parts) - (level - 1)]
        return ".".join([p for p in parts if p] + ([mod] if mod else []))


class Project:
    def __init__(self, root: str):
        self.root = root
        self.mods: Dict[str, Module] = {}
        self.settings: Dict[str, object] = {}
        self.settings_mod = None
        mp = os.path.join(root, "manage.py")
        if os.path.isfile(mp):
            m = re.search(r"DJANGO_SETTINGS_MODULE['\"]\s*,\s*['\"]([\w.]+)['\"]", open(mp, encoding="utf-8").read())
            if m:
                self.settings_mod = m.group(1)
        if not self.settings_mod:
            for dp, dns, fns in os.walk(root):
                if "settings.py" in fns:
                    self.settings_mod = os.path.relpath(os.path.join(dp, "settings"), root).replace(os.sep, ".")
                    break
        if self.settings_mod and self.exists(self.settings_mod):
            for n in self.mod(self.settings_mod).tree.body:
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    try:
                        self.settings[n.targets[0].id] = ast.literal_eval(n.value)
                    except ValueError:
                        self.settings[n.targets[0].id] = ast.unparse(n.value)

    def exists(self, dotted: str) -> bool:
        base = os.path.join(self.root, *dotted.split("."))
        return os.path.isfile(base + ".py") or os.path.isfile(os.path.join(base, "__init__.py"))

    def mod(self, dotted: str) -> Module:
        if dotted not in self.mods:
            self.mods[dotted] = Module(self.root, dotted)
        return self.mods[dotted]


# ---- urls -----------------------------------------------------------------------------------------

class Route:
    def __init__(self, path, params, view, name, where):
        self.path = path      # Starlette path
        self.params = params  # [(name, annotation)]
        self.view = view      # ("func"|"class", module, name) or ("template", tpl) or ("redirect", url, permanent)
        self.name = name
        self.where = where
        self.problem = None


class Urls:
    def __init__(self, proj: Project, rep: Report):
        self.proj = proj
        self.rep = rep
        self.routes: List[Route] = []
        self.regex_conv: Dict[str, str] = {}

    def conv_for(self, regex: str) -> str:
        if regex not in self.regex_conv:
            self.regex_conv[regex] = "re%d" % len(self.regex_conv)
        return self.regex_conv[regex]

    # Django path() -> Starlette path
    def from_path(self, route: str, where: str):
        out, params, pos = [], [], 0
        for m in re.finditer(r"<(?:(\w+):)?(\w+)>", route):
            out.append(route[pos:m.start()])
            conv = m.group(1) or "str"
            if conv not in CONVERTERS:
                return None, None, "path converter <%s:...> (register_converter) is not converted" % conv
            c, ann = CONVERTERS[conv]
            out.append("{%s%s}" % (m.group(2), ":" + c if c else ""))
            params.append((m.group(2), ann))
            pos = m.end()
        out.append(route[pos:])
        return "".join(out), params, None

    # Django re_path() -> Starlette path with one registered convertor per named group
    def from_regex(self, rx: str, where: str, final: bool):
        s = rx[1:] if rx.startswith("^") else rx
        out, params, i, end_anchor = [], [], 0, False
        while i < len(s):
            ch = s[i]
            if s.startswith("(?P<", i) or (ch == "(" and not s.startswith("(?", i)):
                if ch == "(" and not s.startswith("(?P<", i):
                    j = i
                    name = "_pos%d" % len([p for p in params if p[0].startswith("_pos")])
                else:
                    j = s.index(">", i)
                    name = s[i + 4:j]
                depth, k = 1, j + 1
                while k < len(s) and depth:
                    if s[k] == "\\":
                        k += 2
                        continue
                    depth += {"(": 1, ")": -1}.get(s[k], 0)
                    k += 1
                inner = s[j + 1:k - 1]
                if "(?P<" in inner:
                    return None, None, "nested named groups in re_path %r" % rx
                out.append("{%s:%s}" % (name, self.conv_for(inner)))
                params.append((name, "str"))
                i = k
            elif ch == "\\" and i + 1 < len(s) and not s[i + 1].isalnum():
                out.append(s[i + 1])
                i += 2
            elif ch == "$" and i == len(s) - 1:
                end_anchor = True
                i += 1
            elif ch in ".^$*+?{}[]|()\\":
                return None, None, "re_path %r: regex outside groups (classes, quantifiers, alternation) is not converted" % rx
            else:
                out.append(ch)
                i += 1
        kinds = {p[0].startswith("_pos") for p in params}
        if len(kinds) > 1:
            return None, None, "re_path %r mixes named and unnamed groups (Django ignores the unnamed ones); not converted" % rx
        if final and not end_anchor:
            self.rep.note("re_path %r has no `$`: Django matches it as a prefix, the converted route matches the whole path only." % rx)
        return "".join(out), params, None

    def imports(self, mod: Module) -> Dict[str, tuple]:
        names = {}
        for n in ast.walk(mod.tree):
            if isinstance(n, ast.ImportFrom):
                base = mod.resolve(n.level, n.module)
                for a in n.names:
                    local = a.asname or a.name
                    sub = (base + "." + a.name) if base else a.name
                    if self.proj.exists(sub) and not (n.module or "").startswith("django"):
                        names[local] = ("module", sub)
                    else:
                        names[local] = ("attr", base, a.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    names[a.asname or a.name.split(".")[0]] = ("module", a.asname and a.name or a.name.split(".")[0])
        return names

    def ref(self, e: ast.expr, names, mod: Module):
        """A view expression -> ("module_or_base", dotted, name) or None."""
        if isinstance(e, ast.Name):
            t = names.get(e.id)
            if t and t[0] == "attr":
                return t[1], t[2]
            if e.id in mod.defs():
                return mod.dotted, e.id
            return None
        if isinstance(e, ast.Attribute):
            chain = []
            x = e
            while isinstance(x, ast.Attribute):
                chain.insert(0, x.attr)
                x = x.value
            if isinstance(x, ast.Name):
                t = names.get(x.id)
                base = t[1] if t and t[0] == "module" else (t[1] + "." + t[2] if t else None)
                if base is None:
                    return None
                dotted = ".".join([base] + chain[:-1])
                return dotted, chain[-1]
        return None

    def walk(self, dotted: str, prefix: str, ns: str, params) -> None:
        if not self.proj.exists(dotted):
            self.rep.problem(dotted, "urls module not found")
            return
        mod = self.proj.mod(dotted)
        names = self.imports(mod)
        lists = {}
        app_name = ""
        pats: List[ast.expr] = []
        for n in mod.tree.body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                t = n.targets[0].id
                if t == "app_name":
                    app_name = _const(n.value) or ""
                elif isinstance(n.value, (ast.List, ast.Tuple)):
                    lists[t] = n.value.elts
                    if t == "urlpatterns":
                        pats = list(n.value.elts)
            elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and n.target.id == "urlpatterns":
                if isinstance(n.value, (ast.List, ast.Tuple)):
                    pats += n.value.elts
                else:
                    self.rep.problem("%s:%d" % (mod.rel, n.lineno), "urlpatterns += %s is not converted" % ast.unparse(n.value))
        self.items(pats, mod, names, lists, prefix, ns if not app_name else (ns or app_name), params)

    def items(self, pats, mod, names, lists, prefix, ns, params) -> None:
        for e in pats:
            where = "%s:%d" % (mod.rel, e.lineno)
            if not (isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("path", "re_path", "url")):
                self.rep.problem(where, "url entry not converted: %s" % ast.unparse(e))
                continue
            route = _const(e.args[0]) if e.args else None
            if not isinstance(route, str) or len(e.args) < 2:
                self.rep.problem(where, "url entry not converted: %s" % ast.unparse(e))
                continue
            target = e.args[1]
            inc = isinstance(target, ast.Call) and isinstance(target.func, ast.Name) and target.func.id == "include"
            if e.func.id == "path":
                p, ps, err = self.from_path(route, where)
            else:
                p, ps, err = self.from_regex(route, where, not inc)
            if err:
                self.rep.problem(where, err)
                self.rep.routes.append((["?"], "/" + prefix + route, ast.unparse(target), False, err))
                continue
            full, allp = prefix + p, params + ps
            if inc:
                arg = target.args[0] if target.args else None
                sub_ns = _const(_kw(target, "namespace")) or ""
                if isinstance(arg, ast.Tuple) and arg.elts:
                    sub_ns = sub_ns or (_const(arg.elts[1]) if len(arg.elts) > 1 else "")
                    arg = arg.elts[0]
                nsfull = ":".join(x for x in (ns, sub_ns) if x)
                if isinstance(_const(arg), str):
                    self.walk(_const(arg), full, nsfull, allp)
                elif isinstance(arg, ast.List):
                    self.items(arg.elts, mod, names, lists, full, nsfull, allp)
                elif isinstance(arg, ast.Name) and arg.id in lists:
                    self.items(lists[arg.id], mod, names, lists, full, nsfull, allp)
                else:
                    self.rep.problem(where, "include(%s) is not converted" % ast.unparse(arg))
                continue
            name = _const(_kw(e, "name"))
            if len(e.args) > 2 or _kw(e, "kwargs") is not None:
                self.rep.problem(where, "extra view kwargs in %s are not converted" % ast.unparse(e))
                self.rep.routes.append((["?"], "/" + full, ast.unparse(target), False, "extra view kwargs"))
                continue
            view = self.view(target, names, mod, where)
            if view is None:
                continue
            r = Route("/" + full, allp, view, (ns + ":" + name) if (ns and name) else name, where)
            self.routes.append(r)

    def view(self, target, names, mod, where):
        if isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute) and target.func.attr == "as_view":
            ref = self.ref(target.func.value, names, mod)
            if ref and ref[0].startswith("django"):
                if ref[1] == "TemplateView" and isinstance(_const(_kw(target, "template_name")), str):
                    return ("template", _const(_kw(target, "template_name")))
                if ref[1] == "RedirectView" and isinstance(_const(_kw(target, "url")), str):
                    perm = _kw(target, "permanent")
                    return ("redirect", _const(_kw(target, "url")), bool(perm is not None and _const(perm)))
                self.rep.problem(where, "%s is not converted" % ast.unparse(target))
                self.rep.routes.append((["?"], "", ast.unparse(target), False, "generic view not converted"))
                return None
            if ref is None or target.args or target.keywords:
                self.rep.problem(where, "class view %s is not converted (unknown class or as_view() arguments)" % ast.unparse(target))
                self.rep.routes.append((["?"], "", ast.unparse(target), False, "class view not converted"))
                return None
            return ("class", ref[0], ref[1])
        ref = self.ref(target, names, mod)
        if ref is None or not self.proj.exists(ref[0]):
            self.rep.problem(where, "view %s could not be resolved" % ast.unparse(target))
            self.rep.routes.append((["?"], "", ast.unparse(target), False, "view not resolved"))
            return None
        return ("func", ref[0], ref[1])


# ---- views ----------------------------------------------------------------------------------------

class _ReqTx(ast.NodeTransformer):
    def __init__(self, req: str, cls: Optional[str] = None, cls_attrs=()):
        self.req = req
        self.cls = cls
        self.cls_attrs = set(cls_attrs)
        self.post = False
        self.body = False
        self.session = False
        self.files = False
        self.problems: List[str] = []

    def _is_req(self, n) -> bool:
        return isinstance(n, ast.Name) and n.id == self.req

    def _meta(self, key, default_args):
        R = self.req
        if not isinstance(key, str):
            return None
        h = None
        if key.startswith("HTTP_"):
            h = key[5:].lower().replace("_", "-")
        elif key in ("CONTENT_TYPE", "CONTENT_LENGTH"):
            h = key.lower().replace("_", "-")
        if h:
            if default_args is None:
                return _expr("%s.headers[%r]" % (R, h))
            return _expr("%s.headers.get(%r%s)" % (R, h, "".join(", " + ast.unparse(a) for a in default_args)))
        simple = {"REMOTE_ADDR": "(%s.client.host if %s.client else None)" % (R, R), "REQUEST_METHOD": R + ".method",
                  "PATH_INFO": R + ".url.path", "QUERY_STRING": R + ".url.query", "SERVER_NAME": R + ".url.hostname"}
        return _expr(simple[key]) if key in simple else None

    def visit_Call(self, n):
        f = n.func
        if (isinstance(f, ast.Attribute) and f.attr == "get" and isinstance(f.value, ast.Attribute)
                and f.value.attr == "META" and self._is_req(f.value.value) and n.args):
            rep = self._meta(_const(n.args[0]), [self.visit(a) for a in n.args[1:]])
            if rep is not None:
                return rep
        self.generic_visit(n)
        return n

    def visit_Subscript(self, n):
        v = n.value
        if isinstance(v, ast.Attribute) and v.attr == "META" and self._is_req(v.value):
            rep = self._meta(_const(n.slice), None)
            if rep is not None:
                return rep
        self.generic_visit(n)
        return n

    def visit_Attribute(self, n):
        R = self.req
        if self._is_req(n.value):
            a = n.attr
            if a == "GET":
                return _expr(R + ".query_params")
            if a == "POST":
                self.post = True
                return ast.Name("_post", ast.Load())
            if a == "FILES":
                self.files = True
                return ast.Name("_files", ast.Load())
            if a == "body":
                self.body = True
                return ast.Name("_raw", ast.Load())
            if a == "user":
                return _expr("_dj.user(%s)" % R)
            if a == "session":
                self.session = True
                return _expr("_dj.session(%s)" % R)
            if a == "COOKIES":
                return _expr(R + ".cookies")
            if a in ("path", "path_info"):
                return _expr(R + ".url.path")
            if a == "content_type":
                return _expr("%s.headers.get('content-type', '').split(';')[0].strip()" % R)
            return n
        if self.cls and isinstance(n.value, ast.Name) and n.value.id == "self":
            if n.attr in self.cls_attrs:
                return ast.Attribute(ast.Name(self.cls, ast.Load()), n.attr, ast.Load())
            if n.attr == "request":
                return ast.Name(R, ast.Load())
            self.problems.append("self.%s (instance state / helper methods of a class view)" % n.attr)
            return n
        self.generic_visit(n)
        return n


class ModuleOut:
    """One converted Python module (views / models / helpers)."""

    def __init__(self, conv: "Converter", mod: Module):
        self.conv = conv
        self.mod = mod
        self.bad: Dict[str, str] = {}       # unsupported django names -> origin
        self.decos: Dict[str, str] = {}     # decorator names -> canonical
        self.bases: Dict[str, str] = {}     # View / TemplateView / RedirectView
        self.models_import = False
        self.imports: List[str] = []
        self.routed: Dict[str, dict] = {}   # function name -> info
        self.cls_routed: Dict[str, dict] = {}
        self.extra_funcs: Dict[str, str] = {}
        self._scan_imports()

    def _scan_imports(self) -> None:
        mod, rep = self.mod, self.conv.rep
        compat = []
        for n in mod.tree.body:
            where = "%s:%d" % (mod.rel, n.lineno)
            if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "django" and not n.level:
                for a in n.names:
                    local = a.asname or a.name
                    if a.name in COMPAT:
                        compat.append(a.name if not a.asname else "%s as %s" % (a.name, a.asname))
                    elif a.name in DEC_METHODS or a.name in DEC_GUARD or a.name in DEC_DROP or a.name in ("csrf_exempt", "require_http_methods"):
                        self.decos[local] = a.name
                    elif a.name in VIEW_BASES:
                        self.bases[local] = a.name
                    elif a.name == "models" and n.module == "django.db":
                        self.bases[local] = "models"
                    else:
                        self.bad[local] = "%s.%s" % (n.module, a.name)
                        rep.problem(where, "`from %s import %s` is not converted" % (n.module, a.name))
            elif isinstance(n, ast.Import) and any(a.name.split(".")[0] == "django" for a in n.names):
                for a in n.names:
                    self.bad[a.asname or a.name.split(".")[0]] = a.name
                rep.problem(where, "`%s` is not converted" % ast.unparse(n))
            elif isinstance(n, ast.ImportFrom) and (n.level or self.conv.proj.exists((n.module or "").split(".")[0])):
                base = mod.resolve(n.level, n.module)
                parts = []
                for a in n.names:
                    sub = (base + "." + a.name) if base else a.name
                    if self.conv.proj.exists(sub):
                        self.conv.need(sub)
                        parts.append("import %s as %s" % (sub.replace(".", "_"), a.asname or a.name))
                    elif base and self.conv.proj.exists(base):
                        self.conv.need(base)
                        parts.append("from %s import %s" % (base.replace(".", "_"), a.name + (" as " + a.asname if a.asname else "")))
                    else:
                        rep.problem(where, "`%s` could not be resolved" % ast.unparse(n))
                self.imports += parts
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                self.imports.append(ast.unparse(n))
        if compat:
            self.imports.insert(0, "from _django_compat import " + ", ".join(sorted(set(compat))))

    def check(self, node: ast.AST, req: Optional[str], extra=()) -> List[str]:
        out = list(extra)
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and n.id in self.bad:
                out.append("%s (%s)" % (n.id, self.bad[n.id]))
            if isinstance(n, ast.Name) and self.bases.get(n.id) == "models":
                out.append("django.db.models (%s) inside a view" % n.id)
            if req and isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == req and n.attr not in REQ_OK:
                out.append("request.%s" % n.attr)
            if isinstance(n, ast.Attribute) and n.attr in QS_BAD and isinstance(n.ctx, ast.Load):
                out.append("QuerySet.%s()" % n.attr)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute) and n.value.attr == "objects" and n.attr not in QS_OK:
                out.append("objects.%s()" % n.attr)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("filter", "exclude", "get", "get_or_create", "get_object_or_404"):
                for k in n.keywords:
                    if k.arg and "__" in k.arg:
                        if k.arg.split("__")[-1] in UNSUP_LOOKUPS:
                            out.append("lookup %s=" % k.arg)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("get_object_or_404", "get_list_or_404"):
                for k in n.keywords:
                    if k.arg and "__" in k.arg and k.arg.split("__")[-1] in UNSUP_LOOKUPS:
                        out.append("lookup %s=" % k.arg)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "render" and len(n.args) > 1:
                tpl = _const(n.args[1])
                if isinstance(tpl, str):
                    out += ["template %s: %s" % (tpl, p) for p in self.conv.template_problems(tpl)]
        seen, res = set(), []
        for x in out:
            if x not in seen:
                seen.add(x)
                res.append(x)
        return res

    def decorators(self, fn, where) -> Tuple[Optional[List[str]], List[str], List[str]]:
        methods, guards, problems = None, [], []
        for d in fn.decorator_list:
            name = d.func.id if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) else (d.id if isinstance(d, ast.Name) else None)
            canon = self.decos.get(name or "")
            if canon == "csrf_exempt":
                continue
            if canon in DEC_METHODS:
                methods = DEC_METHODS[canon]
            elif canon == "require_http_methods" and isinstance(d, ast.Call) and d.args:
                try:
                    methods = [str(m).upper() for m in ast.literal_eval(d.args[0])]
                except ValueError:
                    problems.append("require_http_methods(%s)" % ast.unparse(d.args[0]))
            elif canon in DEC_GUARD:
                guards.append(canon)
                self.conv.rep.problem(where, "@%s is not converted: the route answers 501 until MIDDLEWARE[%r] is set in _django_compat" % (ast.unparse(d), canon))
            elif canon in DEC_DROP:
                self.conv.rep.note("%s: @%s was dropped (caching / header decorator)" % (where, ast.unparse(d)))
            else:
                problems.append("decorator @%s" % ast.unparse(d))
        return methods, guards, problems

    def func_view(self, fn, path_params, cls=None, cls_attrs=(), fname=None):
        """Translate one view function or class-view method -> (code, problems)."""
        args = fn.args
        pos = [a.arg for a in args.args]
        if cls:
            pos = pos[1:]
        if not pos:
            return None, ["view has no request parameter"]
        req, rest = pos[0], pos[1:]
        problems = []
        if args.vararg:
            problems.append("*%s parameter" % args.vararg.arg)
        pnames = [p for p, _ in path_params]
        defaults = dict(zip(reversed(rest), reversed([ast.unparse(d) for d in args.defaults])))
        if args.kwarg:
            problems.append("**%s parameter" % args.kwarg.arg)
        for p in rest:
            if p not in pnames and p not in defaults:
                problems.append("parameter %s is not captured by the URL" % p)
        for p in pnames:
            if p not in rest:
                problems.append("URL captures %s but the view has no such parameter" % p)
        tx = _ReqTx(req, cls, cls_attrs)
        body = [tx.visit(copy.deepcopy(s)) for s in fn.body]  # the same view may be translated twice
        mod = ast.Module(body=body, type_ignores=[])
        ast.fix_missing_locations(mod)
        problems += tx.problems + self.check(mod, req)
        if tx.session:
            self.conv.uses_session = True
        if problems:
            return None, problems
        ann = dict(path_params)
        sig = ["%s: Request" % req] + ["%s: %s%s" % (p, ann.get(p, "str"), (" = " + defaults[p]) if p in defaults and p not in ann else "")
                                         for p in rest]
        pre = []
        if tx.body:
            pre.append("_raw = await _dj.body(%s)" % req)
        if tx.post:
            pre.append("_post = await _dj.post(%s)" % req)
        if tx.files:
            pre.append("_files = await _dj.files(%s)" % req)
        text = "async def %s(%s):\n" % (fname or fn.name, ", ".join(sig))
        if ast.get_docstring(fn) is None or not pre:
            text += _indent("\n".join(pre + [ast.unparse(mod)]))
        else:
            text += _indent("\n".join([ast.unparse(body[0])] + pre + [ast.unparse(ast.Module(body=body[1:], type_ignores=[]))]))
        return text + "\n", []

    def render(self) -> str:
        """Module text; routed functions / classes are replaced by their translations."""
        mod = self.mod
        out = ["# generated by 2rfastapi django from %s" % mod.rel,
               "import uuid", "from fastapi import Request", "import _django_compat as _dj"] + self.imports + [""]
        for n in mod.tree.body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                continue
            where = "%s:%d" % (mod.rel, n.lineno)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in self.routed:
                info = self.routed[n.name]
                if info.get("code"):
                    out.append(info["code"])
                continue
            if isinstance(n, ast.ClassDef) and n.name in self.cls_routed:
                out.append(self.cls_routed[n.name]["code"])
                continue
            if isinstance(n, ast.ClassDef) and self.conv.is_model(self, n):
                out.append(self.conv.model_code(self, n))
                continue
            outside = ast.Module(body=[], type_ignores=[])
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                outside.body = [ast.Expr(d) for d in n.decorator_list]
            elif isinstance(n, ast.ClassDef):
                outside.body = [ast.Expr(d) for d in n.decorator_list + n.bases] + [s for s in n.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
            else:
                outside.body = [n]
            bad = [x for x in self.check(outside, None) if not x.startswith("objects.")]
            bad += sorted({"%s (Django)" % x.id for x in ast.walk(outside) if isinstance(x, ast.Name)
                           and (x.id in self.decos or (x.id in self.bases and self.bases[x.id] != "models"))})
            if bad:
                self.conv.rep.problem(where, "statement commented out: %s" % ", ".join(bad))
                out.append("# TODO(2rfastapi): not converted (%s)\n%s\n" % (", ".join(bad), _comment(ast.get_source_segment(mod.src, n) or ast.unparse(n))))
            else:
                out.append(ast.get_source_segment(mod.src, n) or ast.unparse(n))
                out.append("")
        out += list(self.extra_funcs.values())
        return "\n".join(out) + "\n"


# ---- converter ------------------------------------------------------------------------------------

_TPL_REWRITES = [
    (re.compile(r"{%\s*static\s+(\"[^\"]*\"|'[^']*'|[\w.]+)\s*%}"), r"{{ django_static(\1) }}"),
    (re.compile(r"{%\s*url\s+((?:\"[^\"]*\"|'[^']*')(?:\s+(?!as\b)(?:[\w.]+=)?(?:\"[^\"]*\"|'[^']*'|[\w.]+))*)\s+as\s+(\w+)\s*%}"),
     lambda m: "{%% set %s = %s %%}" % (m.group(2), _url_tag(m.group(1))[3:-3])),
    (re.compile(r"{%\s*empty\s*%}"), "{% else %}"),
    (re.compile(r"({{\s*[\w.]+\.(?:as_p|as_div|as_ul|as_table|non_field_errors))(\s*(?:\|[^}]*)?}})"), r"\1()\2"),
    (re.compile(r"{%\s*csrf_token\s*%}"), ""),
    (re.compile(r"{%\s*url\s+((?:\"[^\"]*\"|'[^']*')(?:\s+(?!as\b)(?:[\w.]+=)?(?:\"[^\"]*\"|'[^']*'|[\w.]+))*)\s*%}"), lambda m: _url_tag(m.group(1))),
    (re.compile(r"{%\s*load\s+[\w ]+%}"), ""),
    (re.compile(r"forloop\.counter0"), "loop.index0"),
    (re.compile(r"forloop\.counter"), "loop.index"),
    (re.compile(r"forloop\.revcounter0"), "loop.revindex0"),
    (re.compile(r"forloop\.revcounter"), "loop.revindex"),
    (re.compile(r"forloop\.first"), "loop.first"),
    (re.compile(r"forloop\.last"), "loop.last"),
    (re.compile(r"\|(\w+):(\"[^\"]*\"|'[^']*'|[\w.]+)"), r"|\1(\2)"),
]
_TPL_BAD = re.compile(r"{%\s*(url|static|with|ifchanged|cycle|regroup|spaceless|now|widthratio|templatetag|lorem|firstof|ifequal|ifnotequal|comment|trans|blocktrans|translate|blocktranslate)\b")
_TPL_BAD_FILTERS = re.compile(r"\|(date|time|timesince|timeuntil|linebreaksbr|linebreaks|yesno|pluralize|floatformat|slugify|truncatechars|truncatewords|naturaltime|intcomma|default_if_none|add|cut|stringformat|safeseq|escapejs|urlize|dictsort)\b")


def _url_tag(args: str) -> str:
    """{% url 'name' a b k=v %} -> {{ django_url('name', a, b, k=v) }} (reverse() in the generated runtime)."""
    toks = re.findall(r"\"[^\"]*\"|'[^']*'|[\w.]+=(?:\"[^\"]*\"|'[^']*'|[\w.]+)|[\w.]+", args)
    return "{{ django_url(%s) }}" % ", ".join(toks)


class Converter:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.proj = Project(self.root)
        self.rep = Report()
        self.outs: Dict[str, ModuleOut] = {}
        self.templates: Dict[str, Tuple[str, List[str]]] = {}
        self._load_templates()

    def need(self, dotted: str) -> ModuleOut:
        if dotted not in self.outs:
            self.outs[dotted] = None  # guard against import cycles
            self.outs[dotted] = ModuleOut(self, self.proj.mod(dotted))
        return self.outs[dotted]

    def _load_templates(self) -> None:
        for dp, dns, fns in os.walk(self.root):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git", "node_modules", ".venv", "venv")]
            if os.path.basename(dp) != "templates":
                continue
            for sdp, _, sfns in os.walk(dp):
                for fn in sfns:
                    p = os.path.join(sdp, fn)
                    name = os.path.relpath(p, dp).replace(os.sep, "/")
                    if name in self.templates:
                        continue
                    with open(p, encoding="utf-8") as fh:
                        src = fh.read()
                    if re.search(r"{%\s*csrf_token\s*%}", src):
                        self.rep.note("template %s: {%% csrf_token %%} renders nothing (the CSRF check is not converted)" % name)
                    for rx, rep in _TPL_REWRITES:
                        src = rx.sub(rep, src)
                    probs = sorted({"{%% %s %%}" % m.group(1) for m in _TPL_BAD.finditer(src)} |
                                   {"|%s filter" % m.group(1) for m in _TPL_BAD_FILTERS.finditer(src)})
                    self.templates[name] = (src, probs)
                    for pr in probs:
                        self.rep.problem("template " + name, "%s is not converted (Django template only)" % pr)

    def template_problems(self, name: str) -> List[str]:
        if name not in self.templates:
            return ["not found"]
        return self.templates[name][1]

    # models
    def is_model(self, mo: ModuleOut, n: ast.ClassDef) -> bool:
        for b in n.bases:
            if isinstance(b, ast.Attribute) and isinstance(b.value, ast.Name) and mo.bases.get(b.value.id) == "models" and b.attr == "Model":
                return True
        return False

    def model_code(self, mo: ModuleOut, n: ast.ClassDef) -> str:
        where = "%s:%d" % (mo.mod.rel, n.lineno)
        app = mo.mod.dotted.split(".")[-2] if "." in mo.mod.dotted else mo.mod.dotted
        table = "%s_%s" % (app, n.name.lower())
        cols = ['sa.Column("id", sa.Integer, primary_key=True)']
        fields, fks, ordering, methods, m2m, reverse = [], {}, [], [], [], []
        formf = {}
        for s in n.body:
            if isinstance(s, ast.ClassDef) and s.name == "Meta":
                for m in s.body:
                    if isinstance(m, ast.Assign) and isinstance(m.targets[0], ast.Name):
                        k = m.targets[0].id
                        try:
                            v = ast.literal_eval(m.value)
                        except ValueError:
                            self.rep.problem(where, "Meta.%s is not converted" % k)
                            continue
                        if k == "ordering":
                            ordering = list(v)
                        elif k == "db_table":
                            table = v
                        elif k not in ("verbose_name", "verbose_name_plural"):
                            self.rep.problem(where, "Meta.%s is not converted" % k)
                continue
            if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
                bad = mo.check(s, None)
                if bad:
                    self.rep.problem(where, "%s.%s() commented out: %s" % (n.name, s.name, ", ".join(bad)))
                    methods.append(_comment(ast.unparse(s)))
                else:
                    methods.append(ast.unparse(s))
                continue
            if isinstance(s, ast.Expr) and isinstance(_const(s.value), str):
                continue
            if not (isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)):
                self.rep.problem(where, "%s: `%s` is not converted" % (n.name, ast.unparse(s)))
                continue
            fname, call = s.targets[0].id, s.value
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                    and mo.bases.get(call.func.value.id) == "models"):
                methods.append(ast.unparse(s))
                continue
            kind = call.func.attr
            if kind == "Manager" and fname == "objects":
                continue
            if kind in ("AutoField", "BigAutoField", "SmallAutoField"):
                if fname != "id":
                    self.rep.problem(where, "%s.%s: primary key other than `id` is not converted" % (n.name, fname))
                continue
            for k in call.keywords:
                if k.arg in ("primary_key",) and _const(k.value):
                    self.rep.problem(where, "%s.%s: primary_key on a non-id field is not converted" % (n.name, fname))
                if k.arg in ("db_column", "db_index", "validators"):
                    self.rep.problem(where, "%s.%s: %s= is ignored" % (n.name, fname, k.arg))
            null = bool(_const(_kw(call, "null")))
            fopts = {}
            for k in ("max_length", "blank", "null", "auto_now", "auto_now_add", "editable", "choices", "upload_to"):
                if _kw(call, k) is not None:
                    try:
                        fopts[k] = ast.literal_eval(_kw(call, k))
                    except ValueError:
                        if k == "upload_to":
                            self.rep.problem(where, "%s.%s: upload_to=%s is not a literal; files are saved at the top of MEDIA_ROOT" % (n.name, fname, ast.unparse(_kw(call, k))))
                        if k == "choices":
                            self.rep.problem(where, "%s.%s: choices=%s is not a literal; ModelForm does not check it" % (n.name, fname, ast.unparse(_kw(call, k))))
            default_n = _kw(call, "default")
            default = "None"
            if default_n is not None:
                bad = mo.check(default_n, None)
                if bad:
                    self.rep.problem(where, "%s.%s: default=%s is not converted" % (n.name, fname, ast.unparse(default_n)))
                else:
                    default = ast.unparse(default_n)
            elif kind in STR_FIELDS and not null:
                default = "''"
            add, now = bool(_const(_kw(call, "auto_now_add"))), bool(_const(_kw(call, "auto_now")))
            extra = ", unique=True" if _const(_kw(call, "unique")) else ""
            if kind == "ManyToManyField":
                target = call.args[0] if call.args else _kw(call, "to")
                tname = _const(target) if isinstance(target, ast.Constant) else (target.id if isinstance(target, ast.Name) else None)
                through = _kw(call, "through")
                if through is not None:
                    tm = self._through(mo, n.name, fname, tname, through, _kw(call, "through_fields"), where)
                    if tm is None:
                        continue
                    if tname == "self":
                        tname = n.name
                    m2m.append("%r: (%r, %r, %r, %r)" % (fname, tname, self._table_of(mo, tm[0], app), tm[1], tm[2]))
                    rel = self._related_name(call, n.name, where, fname)
                    if rel:
                        reverse.append("_dj.reverse_m2m(%r, %r, %r, %r, %r)" % (tname, rel, n.name, fname, self._query_name(call, n.name)))
                    self.rep.note("%s.%s: ManyToManyField(through=%s) uses the %s table; ModelForm leaves this field out, as Django does for a custom through model"
                                  % (n.name, fname, tm[0], tm[0]))
                    continue
                if not tname or "." in tname:
                    self.rep.problem(where, "%s.%s: ManyToManyField(%s) is not converted (other app)" % (n.name, fname, ast.unparse(call)[len("models.ManyToManyField("):-1]))
                    continue
                selfref = tname in ("self", n.name)
                if tname == "self":
                    tname = n.name
                sym = selfref and _const(_kw(call, "symmetrical")) is not False
                formf[fname] = (kind, dict(fopts, to=tname))
                ttable = table if selfref else self._table_of(mo, tname, app)
                if selfref:
                    own, other = "from_%s_id" % n.name.lower(), "to_%s_id" % n.name.lower()
                else:
                    own, other = n.name.lower() + "_id", tname.lower() + "_id"
                m2m.append("%r: (%r, sa.Table(%r, _dj.metadata, sa.Column(\"id\", sa.Integer, primary_key=True), "
                           "sa.Column(%r, sa.Integer, sa.ForeignKey(\"%s.id\"), nullable=False), "
                           "sa.Column(%r, sa.Integer, sa.ForeignKey(\"%s.id\"), nullable=False), sa.UniqueConstraint(%r, %r)), %r, %r)"
                           % (fname, tname, "%s_%s" % (table, fname), own, table, other, ttable, own, other, own, other))
                if sym:
                    m2m[-1] = m2m[-1][:-1] + ", True)"
                    continue  # symmetrical: no reverse accessor, as in Django
                rel = self._related_name(call, n.name, where, fname)
                if rel:
                    reverse.append("_dj.reverse_m2m(%r, %r, %r, %r, %r)" % (tname, rel, n.name, fname, self._query_name(call, n.name)))
                continue
            if kind in ("ForeignKey", "OneToOneField"):
                target = call.args[0] if call.args else _kw(call, "to")
                tname = _const(target) if isinstance(target, ast.Constant) else (target.id if isinstance(target, ast.Name) else None)
                if tname == "self":
                    tname = n.name
                if not tname:
                    self.rep.problem(where, "%s.%s: ForeignKey target %s is not converted" % (n.name, fname, ast.unparse(target)))
                    continue
                if "." in tname:
                    a2, m2 = tname.split(".")
                    ttable = "%s_%s" % (a2.lower(), m2.lower())
                    tname = m2
                else:
                    ttable = self._table_of(mo, tname, app)
                ondel = _kw(call, "on_delete")
                if ondel is not None and not ast.unparse(ondel).endswith("CASCADE"):
                    self.rep.note("%s.%s: on_delete=%s is not enforced (the database default applies)" % (n.name, fname, ast.unparse(ondel)))
                elif ondel is not None:
                    self.rep.note("%s.%s: on_delete=CASCADE is not enforced by the generated code (rows are not deleted in cascade)" % (n.name, fname))
                if kind == "OneToOneField":
                    extra = ", unique=True"
                cols.append('sa.Column("%s_id", sa.Integer, sa.ForeignKey("%s.id"), nullable=%s%s)' % (fname, ttable, null, extra))
                formf[fname] = (kind, dict(fopts, to=tname))
                fields.append((fname, fname + "_id", default, False, False))
                fks[fname] = tname
                rel = self._related_name(call, n.name, where, fname)
                if rel:
                    reverse.append("_dj.reverse_fk(%r, %r, %r, %r, %s, %r)" % (tname, rel, n.name, fname, kind == "OneToOneField", self._query_name(call, n.name)))
                continue
            if kind not in FIELD_TYPES:
                self.rep.problem(where, "%s.%s: models.%s is not converted (field left out)" % (n.name, fname, kind))
                continue
            formf[fname] = (kind, fopts)
            typ = "sa." + FIELD_TYPES[kind]
            ml = _const(_kw(call, "max_length"))
            if FIELD_TYPES[kind] == "String":
                typ += "(%d)" % (ml or {"SlugField": 50, "EmailField": 254, "URLField": 200, "FileField": 100}.get(kind, 255))
                if kind == "FileField" and _kw(call, "default") is None:
                    extra += ", default=''"  # Django stores '' for "no file"
            elif kind == "DecimalField":
                typ += "(%s, %s)" % (_const(_kw(call, "max_digits")) or 10, _const(_kw(call, "decimal_places")) or 2)
            nullable = null or add or now
            cols.append('sa.Column("%s", %s, nullable=%s%s)' % (fname, typ, nullable, extra))
            fields.append((fname, fname, default, add, now))
        lines = ["class %s(_dj.Model):" % n.name,
                 "    _table = sa.Table(%r, _dj.metadata,\n        %s)" % (table, ",\n        ".join(cols)),
                 "    _fields = (%s)" % "".join("(%r, %r, %s, %s, %s), " % f for f in fields),
                 "    _fks = %r" % fks,
                 "    _form_fields = %r" % formf,
                 "    _m2m = {%s}" % ",\n            ".join(m2m),
                 "    _ordering = %r" % (tuple(ordering),),
                 "    objects = _dj.Manager()"]
        for m in methods:
            lines.append(_indent(m))
        return "\n".join(lines + [""] + reverse) + "\n\n"

    def _query_name(self, call, model):
        """Name used in lookups across the reverse relation: related_query_name=, related_name=, else <model>."""
        for k in ("related_query_name", "related_name"):
            v = _const(_kw(call, k))
            if isinstance(v, str) and "%" not in v and not v.endswith("+"):
                return v
        return model.lower()

    def _related_name(self, call, model, where, fname):
        """Accessor on the target model: related_name=, else <model>_set (<model> for OneToOne); '+' means none."""
        rn = _kw(call, "related_name")
        if rn is None:
            return model.lower() if call.func.attr == "OneToOneField" else model.lower() + "_set"
        v = _const(rn)
        if not isinstance(v, str) or "%" in v:
            self.rep.problem(where, "%s.%s: related_name=%s is not converted" % (model, fname, ast.unparse(rn)))
            return None
        return None if v.endswith("+") else v

    def _through(self, mo, src, fname, tname, through, through_fields, where):
        """(through model, source column, target column) from the through model's ForeignKeys, or None (reported)."""
        name = _const(through) if isinstance(through, ast.Constant) else (through.id if isinstance(through, ast.Name) else None)
        if tname == "self":
            tname = src
        cls = next((c for c in mo.mod.tree.body if isinstance(c, ast.ClassDef) and c.name == name), None) if name else None
        if cls is None or not tname or "." in str(tname):
            self.rep.problem(where, "%s.%s: through=%s must be a model of the same models.py (not converted)" % (src, fname, ast.unparse(through)))
            return None
        fks = []                                     # (field, target model)
        for s in cls.body:
            if isinstance(s, ast.Assign) and isinstance(s.value, ast.Call) and isinstance(s.targets[0], ast.Name) \
                    and ast.unparse(s.value.func).split(".")[-1] == "ForeignKey":
                t = s.value.args[0] if s.value.args else _kw(s.value, "to")
                t = _const(t) if isinstance(t, ast.Constant) else (t.id if isinstance(t, ast.Name) else None)
                fks.append((s.targets[0].id, cls.name if t == "self" else t))
        if through_fields is not None:
            try:
                a, b = ast.literal_eval(through_fields)
                return name, a + "_id", b + "_id"
            except (ValueError, TypeError):
                pass
        to_src = [f for f, t in fks if t == src]
        to_tgt = [f for f, t in fks if t == tname]
        if src == tname and len(to_src) == 2:
            return name, to_src[0] + "_id", to_src[1] + "_id"
        if len(to_src) != 1 or len(to_tgt) != 1:
            self.rep.problem(where, "%s.%s: through=%s needs exactly one ForeignKey to %s and one to %s (or through_fields=); not converted" % (src, fname, name, src, tname))
            return None
        return name, to_src[0] + "_id", to_tgt[0] + "_id"

    def _table_of(self, mo: ModuleOut, name: str, app: str) -> str:
        for n in mo.mod.tree.body:
            if isinstance(n, ast.ClassDef) and n.name == name:
                for s in n.body:
                    if isinstance(s, ast.ClassDef) and s.name == "Meta":
                        for m in s.body:
                            if isinstance(m, ast.Assign) and isinstance(m.targets[0], ast.Name) and m.targets[0].id == "db_table":
                                return _const(m.value)
        return "%s_%s" % (app, name.lower())

    # views
    def route_func(self, r: Route):
        """Return [(methods, endpoint_expr, guards)] or raise ValueError(reason)."""
        kind = r.view[0]
        if kind == "template":
            probs = self.template_problems(r.view[1])
            if probs:
                raise ValueError("template %s: %s" % (r.view[1], ", ".join(probs)))
            key = "tpl_%d" % len(self.extra)
            self.extra.append("async def _%s(request: Request%s):\n    return _dj.render(request, %r, %s)\n" % (
                key, "".join(", %s: %s" % p for p in r.params), r.view[1], "{%s}" % ", ".join("%r: %s" % (p, p) for p, _ in r.params)))
            return [(["GET", "HEAD"], "_" + key, [])]
        if kind == "redirect":
            key = "redir_%d" % len(self.extra)
            self.extra.append("async def _%s(request: Request%s):\n    return _dj.%s(%r.format(**request.path_params))\n" % (
                key, "".join(", %s: %s" % p for p in r.params),
                "HttpResponsePermanentRedirect" if r.view[2] else "HttpResponseRedirect",
                re.sub(r"%\((\w+)\)s", r"{\1}", r.view[1])))
            return [(ALL_METHODS, "_" + key, [])]
        mo = self.need(r.view[1])
        defs = mo.mod.defs()
        node = defs.get(r.view[2])
        where = "%s:%d" % (mo.mod.rel, node.lineno) if node is not None else r.where
        if node is None:
            raise ValueError("view %s.%s not found" % r.view[1:])
        if kind in ("func", "class"):
            self._positional(r, node)
        if kind == "func":
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                raise ValueError("%s is not a function" % r.view[2])
            key = "%s|%s" % (r.view[2], ",".join(p for p, _ in r.params))
            info = mo.routed.get(r.view[2])
            if info is None or info["key"] != key:
                if info is not None:
                    # the same view under different URL parameters: give it another name
                    fname = "%s__%d" % (node.name, len(mo.extra_funcs))
                    code, probs = mo.func_view(node, r.params, fname=fname)
                    if probs:
                        raise ValueError("; ".join(probs))
                    mo.extra_funcs[fname] = code
                    methods, guards, dprobs = mo.decorators(node, where)
                    if dprobs:
                        raise ValueError("; ".join(dprobs))
                    return [(methods or ALL_METHODS, "%s.%s" % (mo.mod.out, fname), guards)]
                methods, guards, dprobs = mo.decorators(node, where)
                code, probs = mo.func_view(node, r.params)
                probs = dprobs + probs
                info = {"key": key, "code": code if not probs else None, "methods": methods, "guards": guards, "probs": probs}
                mo.routed[r.view[2]] = info
                if probs:
                    mo.routed[r.view[2]]["code"] = "# TODO(2rfastapi): view not converted: %s\n%s\n" % (
                        "; ".join(probs), _comment(ast.get_source_segment(mo.mod.src, node) or ast.unparse(node)))
            if info["probs"]:
                raise ValueError("; ".join(info["probs"]))
            if self.csrf and (info["methods"] is None or set(info["methods"]) - {"GET", "HEAD", "OPTIONS"}):
                if not any(mo.decos.get(getattr(d, "id", "")) == "csrf_exempt" for d in node.decorator_list):
                    self.rep.note("%s %s: Django's CSRF check (CsrfViewMiddleware) is not converted; unsafe methods are accepted without a token." % (r.path, node.name))
            return [(info["methods"] or ALL_METHODS, "%s.%s" % (mo.mod.out, node.name), info["guards"])]
        # class view
        if not isinstance(node, ast.ClassDef):
            raise ValueError("%s is not a class" % r.view[2])
        base = None
        for b in node.bases:
            nm = b.id if isinstance(b, ast.Name) else (b.attr if isinstance(b, ast.Attribute) else None)
            base = mo.bases.get(nm or "") or base
        if base not in ("View", "TemplateView") or len(node.bases) != 1 or node.decorator_list:
            raise ValueError("class %s: only plain subclasses of django.views.View / TemplateView are converted" % node.name)
        if node.name in mo.cls_routed:
            ci = mo.cls_routed[node.name]
            if ci["params"] != r.params:
                raise ValueError("class view %s used with different URL parameters" % node.name)
            if ci["probs"]:
                raise ValueError("; ".join(ci["probs"]))
            return ci["routes"]
        attrs = {}
        for s in node.body:
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name):
                attrs[s.targets[0].id] = ast.unparse(s.value)
        meths = {s.name: s for s in node.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))}
        probs, funcs, routes = [], [], []
        others = [m for m in meths if m not in HTTP_METHODS]
        if base == "TemplateView":
            if others or set(meths) - {"get"} or "template_name" not in attrs:
                probs.append("TemplateView %s: only `template_name` (no methods) is converted" % node.name)
            else:
                tpl = ast.literal_eval(attrs["template_name"])
                tp = self.template_problems(tpl)
                if tp:
                    probs.append("template %s: %s" % (tpl, ", ".join(tp)))
                funcs.append("async def %s__get(request: Request%s):\n    return _dj.render(request, %r, %s)\n" % (
                    node.name, "".join(", %s: %s" % p for p in r.params), tpl, "{%s}" % ", ".join("%r: %s" % (p, p) for p, _ in r.params)))
                routes.append((["GET", "HEAD"], "%s.%s__get" % (mo.mod.out, node.name), []))
        else:
            if others:
                probs.append("class %s: helper methods %s" % (node.name, ", ".join(others)))
            for m in HTTP_METHODS:
                if m not in meths:
                    continue
                code, p = mo.func_view(meths[m], r.params, cls=node.name, cls_attrs=attrs, fname="%s__%s" % (node.name, m))
                probs += p
                if code:
                    funcs.append(code)
                    ms = [m.upper()] + (["HEAD"] if m == "get" and "head" not in meths else [])
                    routes.append((ms, "%s.%s__%s" % (mo.mod.out, node.name, m), []))
                    if self.csrf and m not in ("get", "head", "options"):
                        self.rep.note("%s %s.%s: Django's CSRF check (CsrfViewMiddleware) is not converted; unsafe methods are accepted without a token." % (r.path, node.name, m))
        if probs:
            code = "# TODO(2rfastapi): class view not converted: %s\n%s\n" % ("; ".join(probs), _comment(ast.get_source_segment(mo.mod.src, node) or ast.unparse(node)))
        else:
            head = "class %s:\n%s\n" % (node.name, _indent("\n".join("%s = %s" % kv for kv in attrs.items()) or "pass"))
            code = head + "\n\n" + "\n\n".join(funcs)
        mo.cls_routed[node.name] = {"code": code, "params": r.params, "probs": probs, "routes": routes}
        if probs:
            raise ValueError("; ".join(probs))
        return routes

    def _positional(self, r: Route, node) -> None:
        """re_path unnamed groups are passed positionally (as Django does): give them the view's parameter names."""
        pos = [p for p, _ in r.params if p.startswith("_pos")]
        if not pos:
            return
        fn = node
        if isinstance(node, ast.ClassDef):
            fn = next((m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name in HTTP_METHODS), None)
            if fn is None:
                return
        names = [a.arg for a in fn.args.args][2 if isinstance(node, ast.ClassDef) else 1:]
        keep = [p for p, _ in r.params if not p.startswith("_pos")]
        free = [n for n in names if n not in keep]
        if len(free) < len(pos):
            raise ValueError("re_path has %d unnamed groups but the view takes %d positional parameters" % (len(pos), len(free)))
        ren = dict(zip(pos, free))
        for old, new in ren.items():
            r.path = r.path.replace("{%s:" % old, "{%s:" % new)
        r.params = [(ren.get(p, p), a) for p, a in r.params]

    def convert(self, out_dir: str) -> Tuple[int, int]:
        st = self.proj.settings
        self.uses_session = False
        self.uses_storage = any("default_storage" in m.src for m in self.proj.mods.values())
        self.csrf = any("CsrfViewMiddleware" in str(m) for m in (st.get("MIDDLEWARE") or []))
        self.extra: List[str] = []
        root_urls = st.get("ROOT_URLCONF")
        if not isinstance(root_urls, str):
            cands = [os.path.relpath(os.path.join(dp, "urls"), self.root).replace(os.sep, ".")
                     for dp, _, fns in os.walk(self.root) if "urls.py" in fns]
            root_urls = sorted(cands, key=len)[0] if cands else None
        if not root_urls:
            raise SystemExit("no urls.py found below %s" % self.root)
        urls = Urls(self.proj, self.rep)
        urls.walk(root_urls, "", "", [])
        reg, ok, todo = [], 0, 0
        route_params = {}
        for i, r in enumerate(urls.routes):
            label = ":".join(r.view[1:3]) if r.view[0] in ("func", "class") else "%s %s" % (r.view[0], r.view[1])
            try:
                ends = self.route_func(r)
            except ValueError as e:
                todo += 1
                reason = str(e)
                self.rep.problem(r.where, "%s -> %s: %s" % (r.path, label, reason))
                self.rep.routes.append((["*"], r.path, label, False, reason))
                reg.append("# TODO(2rfastapi): %s -> %s not converted: %s\nasync def _todo_%d(request: Request):\n"
                           "    raise HTTPException(status_code=501, detail=%r)\n\n"
                           "app.add_api_route(%r, _todo_%d, methods=%r%s)\n" % (
                               r.path, label, reason, i, "Django view %s is not converted (see MIGRATION.md)" % label,
                               r.path, i, ALL_METHODS, ", name=%r" % r.name if r.name else ""))
                continue
            ok += 1
            for j, (methods, ep, guards) in enumerate(ends):
                deps = ", dependencies=[%s]" % ", ".join("Depends(_dj.mw(%r))" % g for g in guards) if guards else ""
                nm = ", name=%r" % r.name if r.name and j == 0 else ""
                reg.append("app.add_api_route(%r, %s, methods=%r%s%s)" % (r.path, ep, methods, nm, deps))
                self.rep.routes.append((methods, r.path, label, True, "501 until MIDDLEWARE is set: " + ", ".join(guards) if guards else ""))
            if r.name:
                route_params[r.name] = [p for p, _ in r.params]
        # write
        os.makedirs(out_dir, exist_ok=True)
        here = os.path.dirname(os.path.abspath(__file__))
        shutil.copyfile(os.path.join(here, "django_runtime.py"), os.path.join(out_dir, "_django_compat.py"))
        shutil.copyfile(os.path.join(here, "django_forms.py"), os.path.join(out_dir, "_django_forms.py"))
        for dotted, mo in list(self.outs.items()):
            text = mo.render()
            if "sa." in text:
                text = text.replace("import _django_compat as _dj\n", "import _django_compat as _dj\nimport sqlalchemy as sa\n", 1)
            _write(os.path.join(out_dir, mo.mod.out + ".py"), text)
        static_dirs = []
        for dp, dns, fns in os.walk(self.root):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git", "node_modules", ".venv", "venv")]
            if os.path.basename(dp) == "static" and dp not in static_dirs:
                static_dirs.append(dp)
                dns[:] = []
        for sd in static_dirs:
            shutil.copytree(sd, os.path.join(out_dir, "static"), dirs_exist_ok=True)
        if self.uses_storage:
            mroot = st.get("MEDIA_ROOT")
            murl = "/" + str(st.get("MEDIA_URL", "media/")).strip("/") + "/"
            main_storage = ["", "_dj.MEDIA_URL = %r" % murl]
            if isinstance(mroot, str) and os.path.isabs(mroot):
                main_storage.append("_dj.MEDIA_ROOT = %r" % mroot)
            self.rep.note("default_storage saves files below MEDIA_ROOT (%s; environment variable DJANGO_MEDIA_ROOT overrides it). Files are not served at MEDIA_URL; serve them with a web server, as Django does in production."
                          % (mroot if isinstance(mroot, str) and os.path.isabs(mroot) else "`media/` next to main.py"))
        else:
            main_storage = []
        if any("django.core.mail" in m.src for m in self.proj.mods.values()):
            em = {k: st[k] for k in ("EMAIL_BACKEND", "EMAIL_HOST", "EMAIL_PORT", "EMAIL_HOST_USER", "EMAIL_USE_TLS",
                                      "EMAIL_USE_SSL", "EMAIL_TIMEOUT", "DEFAULT_FROM_EMAIL") if isinstance(st.get(k), (str, int, bool))}
            main_storage = main_storage + ["_dj.EMAIL.update(%r)" % em]
            self.rep.note("django.core.mail: EMAIL_BACKEND %s (smtp, console, locmem and dummy are converted; file and custom backends fall back to console). The SMTP password is read only from the environment variable DJANGO_EMAIL_HOST_PASSWORD; EMAIL_HOST_PASSWORD in settings.py is never copied."
                          % em.get("EMAIL_BACKEND", "smtp (Django's default)"))
        if any("django.core.cache" in m.src for m in self.proj.mods.values()):
            self.rep.note("django.core.cache is an in-process memory cache (like LocMemCache), per worker process and lost on restart. A shared backend (Redis, Memcached, database) configured in CACHES is not converted; with several workers each has its own cache.")
        surl = st.get("STATIC_URL", "static/")
        surl = "/" + str(surl).strip("/") + "/"
        for name, (src, _) in self.templates.items():
            _write(os.path.join(out_dir, "templates", *name.split("/")), src)
        limit = st.get("DATA_UPLOAD_MAX_MEMORY_SIZE", 2621440)
        if not (limit is None or isinstance(limit, int)):
            self.rep.problem("settings", "DATA_UPLOAD_MAX_MEMORY_SIZE = %s is not a literal; Django's default 2621440 is used" % limit)
            limit = 2621440
        main = [
            "# generated by 2rfastapi django: FastAPI / RFastAPI compatible (see MIGRATION.md)",
            "# Run: uvicorn main:app",
            "import os",
            "import sys",
            "",
            "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))",
            "",
            "import rfastapi",
            "from fastapi import Depends, FastAPI, HTTPException, Request",
            "",
            "import _django_compat as _dj",
            "",
            "_dj.BODY_LIMIT = %r  # settings.DATA_UPLOAD_MAX_MEMORY_SIZE" % limit,
            "_dj.STATIC_URL = %r" % surl,
            "app = FastAPI()",
            "_dj.APP = app",
            "app.add_middleware(_dj.BodyLimit)",
        ]
        main += ["_dj.converter(%r, %r)" % (c, rx) for rx, c in urls.regex_conv.items()]
        main += ["", ""] + ["import %s" % mo.mod.out for mo in self.outs.values()]
        main += ["", "_dj.create_tables()", "", ""] + self.extra + [""] + reg
        if static_dirs:
            main += ["", "from fastapi.staticfiles import StaticFiles", "",
                     "app.mount(%r, StaticFiles(directory=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')), name='static')" % surl.rstrip("/")]
            self.rep.note("Static files from %s are served at %s (Django serves them only with DEBUG / runserver; in production use a web server)."
                          % (", ".join(os.path.relpath(d, self.root).replace(os.sep, "/") for d in static_dirs), surl))
        if self.uses_session:
            age = st.get("SESSION_COOKIE_AGE", 1209600)
            main += ["", "_dj.session_middleware(app, max_age=%r)  # signing key: environment variable DJANGO_SECRET_KEY" % age]
            self.rep.note("request.session uses Starlette's signed cookie `sessionid` (about 4 KB max). Set the environment variable DJANGO_SECRET_KEY; without it a random key is used and sessions end at restart. Django's database sessions are not read.")
        main += main_storage
        main += ["", "_dj.ROUTE_PARAMS = %r" % route_params, "", "rfastapi.accelerate(app)  # after every route is registered", ""]
        _write(os.path.join(out_dir, "main.py"), "\n".join(main))
        _write(os.path.join(out_dir, "requirements.txt"),
               "fastapi\nuvicorn\nsqlalchemy\njinja2\npython-multipart\nopentelemetry-api!=1.46.0\n" + RFASTAPI_NOTE)
        self._report(out_dir, root_urls, ok, todo)
        return ok, todo

    def _report(self, out_dir, root_urls, ok, todo) -> None:
        st = self.proj.settings
        used = {mo.mod.rel for mo in self.outs.values()} | {m.rel for m in self.proj.mods.values()}
        skipped = []
        for dp, dns, fns in os.walk(self.root):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git", "migrations", "templates", "static", ".venv", "venv")]
            for fn in fns:
                rel = os.path.relpath(os.path.join(dp, fn), self.root).replace(os.sep, "/")
                if fn.endswith(".py") and rel not in used and fn not in ("__init__.py", "manage.py"):
                    skipped.append(rel)
        L = ["# MIGRATION report (2rfastapi django)", "",
             "Source: `%s` (ROOT_URLCONF `%s`)." % (os.path.basename(self.root), root_urls), "",
             "日本語: 変換できたルート %d 本、変換できず 501 を返すルート %d 本。下の「未変換」を一つずつ手で移してください。" % (ok, todo),
             "English: %d routes converted, %d routes answer 501 (not converted). Port the items under \"Not converted\" by hand." % (ok, todo),
             "", "Run: `uvicorn main:app` (the database is `db.sqlite3` next to main.py unless `DATABASE_URL` is set).", "",
             "## Routes", "", "| methods | path | view | status |", "|---|---|---|---|"]
        for methods, path, view, good, reason in self.rep.routes:
            L.append("| %s | `%s` | `%s` | %s |" % (",".join(methods), path, view, ("ok" + (" — " + reason if reason else "")) if good else "**501** — " + reason.replace("|", "\\|")))
        L += ["", "## Not converted / 未変換", ""]
        L += ["- `%s`: %s" % (w, m.replace("|", "\\|")) for w, m in self.rep.problems] or ["- none"]
        mws = st.get("MIDDLEWARE") or []
        L += ["", "## Settings / 設定", ""]
        if mws:
            L.append("- MIDDLEWARE is not converted (Django middleware does not run): " + ", ".join("`%s`" % m for m in mws))
        L.append("- DATA_UPLOAD_MAX_MEMORY_SIZE: bodies larger than %s bytes answer 400 (multipart uploads are not limited, as in Django)." % st.get("DATA_UPLOAD_MAX_MEMORY_SIZE", 2621440))
        if "DATABASES" in st:
            L.append("- DATABASES is not read; set `DATABASE_URL` (SQLAlchemy URL). Tables are created if missing; Django migrations are not run.")
        for k in ("INSTALLED_APPS", "AUTH_USER_MODEL", "STATIC_URL", "LOGIN_URL"):
            if k in st:
                L.append("- %s is not converted." % k)
        if skipped:
            L += ["", "## Files not used / 使われなかったファイル", ""] + ["- `%s`" % s for s in sorted(skipped)]
        L += ["", "## Behaviour differences / 挙動の違い", "",
              "- Comments inside converted functions are dropped (the code is regenerated from the syntax tree); module-level code keeps its text.",
              "- Unknown URLs answer FastAPI's JSON 404 (`{\"detail\": \"Not Found\"}`), not Django's HTML page; `Http404` answers 404 with `{\"detail\": ...}`.",
              "- APPEND_SLASH: a missing trailing slash is redirected with 307 (Starlette), Django uses 301.",
              "- Templates are rendered with Jinja2: `{% empty %}`, `forloop.*` and `|filter:arg` are rewritten; Django calls methods in `{{ obj.method }}` automatically, Jinja2 does not.",
              "- Function views without a method decorator accept GET, HEAD, POST, PUT, PATCH and DELETE (Django also accepts any other method).",
              ] + ["- " + n for n in self.rep.notes]
        _write(os.path.join(out_dir, "MIGRATION.md"), "\n".join(L) + "\n")


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def convert_django(root: str, out_dir: str) -> Tuple[int, int]:
    """Translate the Django project at ROOT (the folder with manage.py) into OUT/main.py + modules + MIGRATION.md."""
    return Converter(root).convert(out_dir)
