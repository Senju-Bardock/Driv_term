"""Sharing features for Driv_term: people, roles, general access, link and settings."""
import os
import shutil
import subprocess
import sys

API_PEOPLE = "https://people.googleapis.com/v1"
EXTRA_SCOPES = ("https://www.googleapis.com/auth/contacts.readonly "
                "https://www.googleapis.com/auth/contacts.other.readonly")
ROLES = ("writer", "commenter", "reader")   # the first one is the default
MAX_HINTS = 5

_lang, _errors, _contacts = "en", (OSError,), {}


def configure(lang, errors):
    global _lang, _errors
    _lang, _errors = lang, errors


def L(en, es):
    return es if _lang == "es" else en


def role_name(role):
    names = {"writer": L("Editor", "Editor"), "commenter": L("Commenter", "Comentador"),
            "reader": L("Viewer", "Lector"), "owner": L("Owner", "Propietario")}
    return names.get(role, role)


def clear():
    print("\x1b[2J\x1b[H", end="", flush=True)


def pause():
    input(L("\nPress Enter to continue...", "\nPulsa Enter para continuar..."))


def yes(prompt, default=False):
    a = input("%s [%s]: " % (prompt, L("Y/n", "S/n") if default else L("y/N", "s/N"))).strip().lower()
    return default if not a else a[0] in ("y", "s")


def choose_role(default="writer"):
    print("  " + "  ".join("%d) %s" % (i, role_name(r)) for i, r in enumerate(ROLES, 1)))
    a = input(L("Role [%s]: ", "Permiso [%s]: ") % role_name(default)).strip()
    return ROLES[int(a) - 1] if a in ("1", "2", "3") else default


# ----------------------------------------------------------------- clipboard
def copy_to_clipboard(text):
    if os.name == "nt":
        commands = [["clip"]]
    elif sys.platform == "darwin":
        commands = [["pbcopy"]]
    else:
        commands = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]]
    for cmd in commands:
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), check=True, timeout=10)
                return True
            except (OSError, subprocess.SubprocessError):
                pass
    return False


# ----------------------------------------------------------------- Drive calls
def _path(f, extra=""):
    return "/files/" + f["id"] + extra


def get_meta(drive, f):
    return drive.call(_path(f), {"supportsAllDrives": "true", "fields":
                "name,mimeType,webViewLink,writersCanShare,inheritedPermissionsDisabled"})


def get_permissions(drive, f):
    out, params = [], {"supportsAllDrives": "true", "pageSize": 100,
                        "fields": "nextPageToken,permissions(id,type,role,emailAddress,domain,displayName)"}
    while True:
        d = drive.call(_path(f, "/permissions"), params)
        out += d.get("permissions", [])
        if not d.get("nextPageToken"):
            return out
        params["pageToken"] = d["nextPageToken"]


def copy_link(drive, f):
    link = get_meta(drive, f).get("webViewLink", "")
    if copy_to_clipboard(link):
        print(L("Link copied to clipboard:", "Enlace copiado al portapapeles:"), link)
    else:
        print(L("Could not use the clipboard. Link:", "No se pudo usar el portapapeles. Enlace:"), link)


# ----------------------------------------------------------------- contacts
def load_contacts(drive, can_retry=True):
    """Return {email: name} from Google Contacts, 'other contacts' and Drive history."""
    me = drive.auth.email.lower()
    if me in _contacts:
        return _contacts[me]
    found = {}

    def add(person):
        mail = (person.get("emailAddress") or "").lower()
        if mail and mail != me:
            found[mail] = found.get(mail) or person.get("displayName", "")

    sources = (("/otherContacts", "otherContacts", "readMask"),
                ("/people/me/connections", "connections", "personFields"))
    blocked = None
    for path, key, mask in sources:
        url = API_PEOPLE + path + "?pageSize=1000&%s=names,emailAddresses" % mask
        token = ""
        try:
            while True:
                r = drive.http.send(url + token)
                d = drive.parse(r.read())
                for p in d.get(key, []):
                    name = (p.get("names") or [{}])[0].get("displayName", "")
                    for e in p.get("emailAddresses", []):
                        add({"emailAddress": e.get("value"), "displayName": name})
                if not d.get("nextPageToken"):
                    break
                token = "&pageToken=" + d["nextPageToken"]
        except _errors as e:
            blocked = e
    try:
        d = drive.call("/files", {"pageSize": 200, "fields":
                        "files(owners(emailAddress,displayName),sharingUser(emailAddress,displayName),"
                        "permissions(emailAddress,displayName))"})
        for item in d.get("files", []):
            for p in item.get("owners", []) + item.get("permissions", []) + [item.get("sharingUser", {})]:
                add(p)
    except _errors as e:
        blocked = e
    if blocked is None:
        _contacts[me] = found       # cache only complete results, so failures are retried
        return found
    if can_retry and "insufficient authentication scopes" in str(blocked).lower():
        print(L("This session has no permission to read your contacts.\n"
                "In the browser, tick ALL the checkboxes (or 'Select all').",
                "Esta sesion no tiene permiso para leer tus contactos.\n"
                "En el navegador marca TODAS las casillas (o 'Seleccionar todo')."))
        if yes(L("Authorize again now", "Autorizar de nuevo ahora"), True):
            drive.auth.forget()
            try:
                drive.auth.token()      # no saved token left, so this opens the browser
                return load_contacts(drive, can_retry=False)
            except _errors as e:
                blocked = e
    print(L("Some contacts could not be loaded: %s", "No se cargaron algunos contactos: %s")
          % str(blocked)[:200])
    pause()
    return found


def suggest(contacts, text, skip):
    t = text.strip().lower()
    if not t:
        return []
    hits = []
    for mail, name in contacts.items():
        if mail in skip:
            continue
        if mail.startswith(t) or name.lower().startswith(t):
            hits.append((0, mail, name))
        elif t in mail or t in name.lower():
            hits.append((1, mail, name))
    return [(m, n) for _, m, n in sorted(hits)[:MAX_HINTS]]


# ----------------------------------------------------------------- live input
def _read_keys():
    """Block until a key is pressed. Return a list of characters or key names."""
    if os.name == "nt":
        import msvcrt
        c = msvcrt.getwch()
        if c in ("\x00", "\xe0"):
            return [{"H": "UP", "P": "DOWN"}.get(msvcrt.getwch(), "")]
        return [c]
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)   # keep typed-ahead keys
        data = os.read(fd, 1024).decode("utf-8", "ignore")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if data.startswith("\x1b") and len(data) > 1:
        return [{"\x1b[A": "UP", "\x1b[B": "DOWN"}.get(data, "")]
    return list(data)


def ask_email(contacts, chosen):
    """Line editor with predictions below. Return an email, '' (done), '<' (undo) or None."""
    if not sys.stdin.isatty():
        return input("> ").strip()
    text, pos = "", 0
    while True:
        hints = suggest(contacts, text, chosen)
        pos = min(pos, max(len(hints) - 1, 0))
        width = shutil.get_terminal_size((100, 24)).columns - 1
        line = "> " + text[-(width - 3):]
        out = "\r\x1b[J" + line
        for i, (mail, name) in enumerate(hints):
            item = ("  %s  <%s>" % (name or mail.split("@")[0], mail))[:width]
            out += "\n" + ("\x1b[7m%s\x1b[0m" % item if i == pos else item)
        if hints:
            out += "\x1b[%dA" % len(hints)
        print(out + "\r\x1b[%dC" % len(line), end="", flush=True)
        for key in _read_keys():
            result = False
            if key in ("\r", "\n"):
                result = hints[pos][0] if hints else text.strip()
            elif key == "\x1b":
                result = None
            elif key == "\x03":
                print("\x1b[J")
                raise KeyboardInterrupt
            elif key in ("\b", "\x7f"):
                if text:
                    text = text[:-1]
                elif chosen:
                    result = "<"
            elif key == "\t" and hints:
                text = hints[pos][0]
            elif key == "UP" and hints:
                pos = (pos - 1) % len(hints)
            elif key == "DOWN" and hints:
                pos = (pos + 1) % len(hints)
            elif len(key) == 1 and key.isprintable():
                text, pos = text + key, 0
            if result is not False:
                print("\r\x1b[J", end="")
                return result


# ----------------------------------------------------------------- screens
def add_people(drive, f):
    print(L("Loading contacts...", "Cargando contactos..."))
    contacts, chosen, notice = load_contacts(drive), [], ""
    while True:
        clear()
        print(L("Share '%s'", "Compartir '%s'") % f["name"])
        print(L("Arrows: choose | Tab: complete | Enter: add (empty = continue) | "
                "Backspace on empty: remove last | Esc: cancel",
                "Flechas: elegir | Tab: completar | Enter: añadir (vacio = seguir) | "
                "Borrar en vacio: quitar ultimo | Esc: cancelar"))
        for mail in chosen:
            print("  [%s]" % mail)
        if notice:
            print(">> " + notice)
            notice = ""
        mail = ask_email(contacts, chosen)
        if mail is None:
            return
        if mail == "<":
            chosen.pop()
        elif not mail:
            if chosen:
                break
            return
        else:
            mail = mail.lower()
            if "@" not in mail or mail.endswith("@"):
                mail = mail.rstrip("@") + "@gmail.com"
            if mail not in chosen:
                chosen.append(mail)

    role = choose_role()
    notify = yes(L("Notify people", "Notificar a los usuarios"), True)
    message = []
    if notify:
        print(L("Message (optional). An empty line ends it:", "Mensaje (opcional). Una linea vacia termina:"))
        while True:
            line = input("| ")
            if not line:
                break
            message.append(line)
    while True:
        a = input(L("\nEnter send | l copy link | g general access | s settings | 0 cancel: ",
                    "\nEnter enviar | l copiar enlace | g acceso general | s ajustes | 0 cancelar: ")).strip().lower()
        if a == "0":
            return
        if a == "l":
            copy_link(drive, f)
        elif a == "g":
            general_access(drive, f)
        elif a == "s":
            settings(drive, f)
        elif not a:
            break
    params = {"supportsAllDrives": "true", "sendNotificationEmail": "true" if notify else "false"}
    if message:
        params["emailMessage"] = "\n".join(message)
    for mail in chosen:     # one at a time: Drive rejects concurrent permission changes
        try:
            drive.call(_path(f, "/permissions"), params, "POST",
                        {"type": "user", "role": role, "emailAddress": mail})
            print("  OK   %s (%s)" % (mail, role_name(role)))
        except _errors as e:
            print("  FAIL %s: %s" % (mail, e))
    pause()


def pick_people(people, prompt):
    a = input(prompt).strip().lower()
    if a in ("all", "todos"):
        return people
    picked = [int(x) for x in a.replace(",", " ").split() if x.isdigit()]
    return [people[i - 1] for i in dict.fromkeys(picked) if 1 <= i <= len(people)]


def general_access(drive, f):
    current = [p for p in get_permissions(drive, f) if p["type"] == "anyone"]
    print(L("\n1) Restricted   2) Anyone with the link", "\n1) Restringido   2) Cualquiera con el enlace"))
    a = input("> ").strip()
    params = {"supportsAllDrives": "true"}
    if a == "1":
        for p in current:
            drive.call(_path(f, "/permissions/" + p["id"]), params, "DELETE")
    elif a == "2":
        role = choose_role(current[0]["role"] if current else "reader")
        if current:
            drive.call(_path(f, "/permissions/" + current[0]["id"]), params, "PATCH", {"role": role})
        else:
            drive.call(_path(f, "/permissions"), params, "POST", {"type": "anyone", "role": role})


def settings(drive, f):
    while True:
        m = get_meta(drive, f)
        folder = m.get("mimeType") == "application/vnd.google-apps.folder"
        print(L("\nSettings", "\nConfiguracion"))
        print("  1) [%s] %s" % ("x" if m.get("writersCanShare") else " ", L(
            "Editors can change permissions and share", "Los editores pueden cambiar permisos y compartir")))
        if folder:
            print("  2) [%s] %s" % ("x" if m.get("inheritedPermissionsDisabled") else " ", L(
                "Limit access to this folder", "Limitar el acceso a esta carpeta")))
        a = input(L("Toggle number (0 back): ", "Numero a cambiar (0 volver): ")).strip()
        if a == "1":
            change = {"writersCanShare": not m.get("writersCanShare")}
        elif a == "2" and folder:
            change = {"inheritedPermissionsDisabled": not m.get("inheritedPermissionsDisabled")}
        else:
            return
        drive.call(_path(f), {"supportsAllDrives": "true"}, "PATCH", change)


def share_menu(drive, f):
    while True:
        clear()
        try:
            try:
                perms = get_permissions(drive, f)
            except _errors as e:
                perms = []
                print(L("Cannot read the access list: %s", "No se puede leer la lista de acceso: %s") % e)
            people = [p for p in perms if p["type"] != "anyone"]
            editable = [p for p in people if p["role"] != "owner"]
            anyone = next((p for p in perms if p["type"] == "anyone"), None)
            print(L("Share '%s'\n\nPeople with access:", "Compartir '%s'\n\nPersonas con acceso:") % f["name"])
            for p in people:
                num = editable.index(p) + 1 if p in editable else "-"
                print("  %3s  %-12s %s" % (num, role_name(p["role"]),
                                            p.get("emailAddress") or p.get("domain", "?")))
            print(L("\nGeneral access: ", "\nAcceso general: ") + (
                L("Anyone with the link", "Cualquiera con el enlace") + " (%s)" % role_name(anyone["role"])
                if anyone else L("Restricted", "Restringido")))
            print(L("\n  1) Add people      2) Change role    3) Remove access\n"
                    "  4) General access  5) Copy link      6) Settings        0) Back",
                    "\n  1) Añadir personas  2) Cambiar permiso  3) Dejar de compartir\n"
                    "  4) Acceso general   5) Copiar enlace    6) Configuracion      0) Volver"))
            op = input("\n> ").strip()
            params = {"supportsAllDrives": "true"}
            if op in ("0", ""):
                return
            if op == "1":
                add_people(drive, f)
            elif op in ("2", "3"):
                picked = pick_people(editable, L("Numbers (e.g. 1,3 or all): ", "Numeros (ej. 1,3 o todos): "))
                if not picked:
                    continue
                if op == "2":
                    role = choose_role()
                    for p in picked:
                        drive.call(_path(f, "/permissions/" + p["id"]), params, "PATCH", {"role": role})
                elif yes(L("Remove access for %d", "Quitar acceso a %d") % len(picked)):
                    for p in picked:
                        drive.call(_path(f, "/permissions/" + p["id"]), params, "DELETE")
            elif op == "4":
                general_access(drive, f)
            elif op == "5":
                copy_link(drive, f)
                pause()
            elif op == "6":
                settings(drive, f)
        except KeyboardInterrupt:
            return
        except _errors as e:
            print("Error: %s" % e)
            pause()
