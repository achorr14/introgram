import base64
import hashlib
import html
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import telebot
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOKEN_FILE = os.path.join(_HERE, 'token.txt')


def _get_token():
    t = os.environ.get('BOT_TOKEN', '').strip()
    if not t and os.path.exists(_TOKEN_FILE):
        with open(_TOKEN_FILE, 'r', encoding='utf-8-sig') as f:
            t = f.read().strip()
    while ':' not in t:
        t = input('Вставьте токен бота из @BotFather (вида 123456:ABC...) и нажмите Enter: ').strip()
        if ':' in t:
            with open(_TOKEN_FILE, 'w', encoding='utf-8') as f:
                f.write(t)
            private_file(_TOKEN_FILE)
            print('Токен сохранён в', _TOKEN_FILE)
    return t


TOKEN = _get_token()


class _HideToken(logging.Formatter):
    def __init__(self, inner):
        super().__init__()
        self.inner = inner

    def format(self, record):
        return self.inner.format(record).replace(TOKEN, '<токен скрыт>')


logging.basicConfig(format='%(asctime)s %(levelname)s %(message)s')
for _h in logging.getLogger().handlers + telebot.logger.handlers:
    _h.setFormatter(_HideToken(_h.formatter or logging.Formatter()))
CHANNEL_ID = os.environ.get('CHANNEL_ID', '@zzzzzzzzzzzzzzzxcf')
FIREBASE_URL = os.environ.get('FIREBASE_URL', 'https://introgram-b3725-default-rtdb.firebaseio.com').strip().rstrip('/')
_ADMINS_FILE = os.path.join(_HERE, 'admins.txt')
_admins = os.environ.get('ADMIN_IDS', '')
if not _admins and os.path.exists(_ADMINS_FILE):
    with open(_ADMINS_FILE, 'r', encoding='utf-8-sig') as f:
        _admins = f.read()
ADMIN_IDS = {int(x) for x in re.split(r'[\s,]+', _admins) if x.isdigit()}

PLANS = {
    '1': ('1 месяц', 10, 30),
    '3': ('3 месяца', 25, 90),
    'Y': ('12 месяцев', 50, 365),
}
PRICE_888 = 25
SELLER = os.environ.get('SELLER', 'printlinkedin').lstrip('@')
FREE_COOLDOWN = 24 * 3600

PAL = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
RESERVED_888 = {'77770505', '04127730', '12000012'}

bot = telebot.TeleBot(TOKEN, parse_mode='HTML')
H = html.escape

DB_FILE = os.path.join(_HERE, 'database.json')


def private_file(path):
    """Доступ к файлу только владельцу (на Windows почти не действует)."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


for _p in (_TOKEN_FILE, DB_FILE, _ADMINS_FILE, os.path.join(_HERE, 'premium_key.pem')):
    if os.path.exists(_p):
        private_file(_p)


def load_db():
    if os.path.exists(DB_FILE):
        with open(DB_FILE, 'r', encoding='utf-8') as f:
            d = json.load(f)
    else:
        d = {}
    d.setdefault('users', {})
    d.setdefault('payments', [])
    d.setdefault('orders', {})
    return d


def save_db():
    tmp = DB_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        private_file(tmp)
        json.dump(db, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DB_FILE)


db = load_db()


def user(uid):
    u = db['users'].setdefault(str(uid), {})
    u.setdefault('n7', None)
    u.setdefault('free_t', 0)
    u.setdefault('n888', [])
    u.setdefault('prem', [])
    return u


def fb(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    tries = 3 if method == 'GET' else 1
    for attempt in range(1, tries + 1):
        req = urllib.request.Request(f'{FIREBASE_URL}/{path}.json', data=data, method=method,
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode() or 'null')
        except urllib.error.HTTPError as ex:
            text = ex.read().decode(errors='replace')[:300]
            raise RuntimeError(f'Firebase ответил {ex.code} на {method} {path}: {text}') from ex
        except OSError as ex:
            if attempt == tries:
                raise RuntimeError(f'не удалось соединиться с Firebase ({method} {path}): {ex}') from ex
            time.sleep(attempt)


def explain(err):
    s = str(err)
    if 'ответил 401' in s or 'Permission denied' in s:
        return 'Правила базы запрещают доступ. Firebase → Realtime Database → Rules.'
    if 'ответил 404' in s:
        return 'База по этому адресу не найдена. Проверьте FIREBASE_URL.'
    if 'ответил 402' in s or 'ответил 423' in s or 'ответил 429' in s:
        return 'База отключена или превышен лимит. Проверьте Usage в консоли Firebase.'
    if 'CERTIFICATE_VERIFY_FAILED' in s:
        return 'Python не может проверить SSL-сертификат. Обновите сертификаты или Python; проверьте антивирус и прокси.'
    if 'не удалось соединиться' in s:
        return 'С этого компьютера или сервера нет доступа к Firebase. Проверьте интернет, VPN, прокси, ограничения хостинга.'
    return 'Смотрите текст ошибки.'


def report_error(where, err):
    logging.error('%s: %s | %s', where, err, explain(err), exc_info=err)
    for a in ADMIN_IDS:
        try:
            bot.send_message(a, f'⚠️ {H(where)}\n<code>{H(str(err)[:500])}</code>\n\n{H(explain(err))}')
        except Exception:
            pass


def check_db():
    try:
        fb('GET', 'issued/0')
        print('База Firebase: чтение работает.')
    except Exception as ex:
        print(f'ВНИМАНИЕ! База Firebase недоступна: {ex}\n→ {explain(ex)}')


def norm_key(k):
    return re.sub(r'[^A-Z0-9]', '', str(k).upper())


def key_hash(key):
    return hashlib.sha256(('ig|' + norm_key(key)).encode()).hexdigest()


def gen_key():
    t = ''.join(secrets.choice(PAL) for _ in range(16))
    return '-'.join(t[i:i + 4] for i in range(0, 16, 4))


def ok888(d):
    return d[0] != '0' and not re.search(r'(\d)\1{3}', d) and d not in RESERVED_888


def issue_number(kind):
    key = gen_key()
    h = key_hash(key)
    for _ in range(25):
        if kind == '7':
            d = '9' + str(secrets.randbelow(10 ** 9)).zfill(9)
            if re.search(r'(\d)\1{4}', d):
                continue
        else:
            d = str(10 ** 7 + secrets.randbelow(9 * 10 ** 7))
            if not ok888(d):
                continue
        if fb('GET', 'issued/' + d) is not None:
            continue
        fb('PUT', 'issued/' + d, {'h': h, 't': int(time.time() * 1000)})
        return d, key
    raise RuntimeError('не удалось подобрать свободный номер')


def fmt7(d):
    return f'+7 {d[:3]} {d[3:6]} {d[6:]}'


def fmt888(d):
    return f'+888 {d[:4]} {d[4:]}'


KEY_FILE = os.path.join(_HERE, 'premium_key.pem')


def load_key():
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE, 'rb') as f:
            return serialization.load_pem_private_key(f.read(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    with open(KEY_FILE, 'wb') as f:
        private_file(KEY_FILE)
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    return key


premium_key = load_key()


def b64u(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def public_key():
    return b64u(premium_key.public_key().public_bytes(serialization.Encoding.X962,
                                                      serialization.PublicFormat.UncompressedPoint))


def premium_code(plan):
    body = ''.join(secrets.choice(PAL) for _ in range(8))
    r, s = decode_dss_signature(premium_key.sign(f'introgram|{plan}|{body}'.encode(), ec.ECDSA(hashes.SHA256())))
    return f'P{plan}-{body}.{b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}'


def subscribed(uid):
    if not CHANNEL_ID:
        return True
    try:
        return bot.get_chat_member(CHANNEL_ID, uid).status in ('member', 'administrator', 'creator')
    except Exception:
        return False


def ask_subscribe(chat_id):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton('📢 Подписаться на канал', url=f'https://t.me/{CHANNEL_ID.lstrip("@")}'))
    kb.add(InlineKeyboardButton('✅ Я подписался', callback_data='check_sub'))
    bot.send_message(chat_id, '⚠️ Чтобы пользоваться <b>Introgram</b>, подпишитесь на наш канал.', reply_markup=kb)


def main_kb():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton('💎 Introgram Premium', callback_data='prem'),
        InlineKeyboardButton('📱 Бесплатный номер +7', callback_data='free7'),
        InlineKeyboardButton(f'🔢 Номер +888 — {PRICE_888} ⭐', callback_data='buy888'),
        InlineKeyboardButton('🎟 Мои номера и коды', callback_data='mine'),
        InlineKeyboardButton('❓ Как войти в Introgram', callback_data='help'),
    )
    return kb


def back_kb():
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton('⬅️ В меню', callback_data='menu'))
    return kb


def send_menu(chat_id):
    bot.send_message(
        chat_id,
        '⭐ <b>Introgram</b>\n\n'
        '💎 <b>Premium</b> — фоны и обои профиля, NFT у имени, значок, переливающееся имя, '
        'эксклюзивные рамка и обои, бонусные звёзды.\n'
        '📱 Номер +7 — бесплатно, раз в сутки.\n'
        f'🔢 Анонимный номер +888 — {PRICE_888} ⭐.\n\nВыберите действие:',
        reply_markup=main_kb())


def premium_kb():
    kb = InlineKeyboardMarkup(row_width=1)
    month = PLANS['1'][1]
    for pid, (name, price, _) in PLANS.items():
        months = {'1': 1, '3': 3, 'Y': 12}[pid]
        disc = round(100 - price / (month * months) * 100)
        tail = f'  (−{disc}%)' if months > 1 and disc > 0 else ''
        kb.add(InlineKeyboardButton(f'{name} — {price} ⭐{tail}', callback_data=f'pay_prem_{pid}'))
    kb.add(InlineKeyboardButton('⬅️ В меню', callback_data='menu'))
    return kb


PREM_TEXT = ('💎 <b>Introgram Premium</b>\n\n'
             '• фон, градиент и узор шапки профиля\n'
             '• анимированные обои + эксклюзивные «Космос» и «Неон»\n'
             '• NFT и подарки рядом с ником\n'
             '• значок ⭐ у имени и переливающееся имя\n'
             '• анимированная рамка «Премиум»\n'
             '• +300 ★ на баланс Introgram за каждый месяц\n\n'
             'Выберите тариф — я отправлю вас к продавцу для оплаты. После подтверждения оплаты пришлю код — введите его в Introgram: '
             '<b>Профиль → ⭐ Premium → «Код из бота»</b>.')


# Только личные чаты: в группе ключи и коды увидели бы все участники.
# Эти обработчики должны стоять раньше всех остальных.
@bot.message_handler(func=lambda m: m.chat.type != 'private')
def ignore_groups(m):
    pass


@bot.callback_query_handler(func=lambda c: not c.message or c.message.chat.type != 'private')
def refuse_group_buttons(c):
    bot.answer_callback_query(c.id, 'Откройте бота в личных сообщениях', show_alert=True)


@bot.message_handler(commands=['start'])
def cmd_start(m):
    uid = m.from_user.id
    user(uid)
    arg = m.text.split(maxsplit=1)[1] if len(m.text.split()) > 1 else ''
    if not subscribed(uid):
        db['users'][str(uid)]['pending'] = arg
        save_db()
        ask_subscribe(m.chat.id)
        return
    handle_start_arg(m.chat.id, m.from_user, arg)


def handle_start_arg(chat_id, tg_user, arg):
    mt = re.match(r'^prem_([13Y])', arg or '')
    if mt:
        mu = re.match(r'^prem_[13Y]_([A-Za-z0-9_]{1,32})$', arg)
        create_order(chat_id, tg_user, 'prem:' + mt.group(1), mu.group(1) if mu else '')
        return
    send_menu(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == 'check_sub')
def cb_check_sub(c):
    if not subscribed(c.from_user.id):
        bot.answer_callback_query(c.id, 'Подписка не найдена. Подпишитесь и нажмите ещё раз.', show_alert=True)
        return
    bot.answer_callback_query(c.id, 'Спасибо за подписку!')
    u = user(c.from_user.id)
    arg = u.pop('pending', '')
    save_db()
    handle_start_arg(c.message.chat.id, c.from_user, arg)


def guard(c):
    if subscribed(c.from_user.id):
        return True
    bot.answer_callback_query(c.id)
    ask_subscribe(c.message.chat.id)
    return False


@bot.callback_query_handler(func=lambda c: c.data == 'menu')
def cb_menu(c):
    bot.answer_callback_query(c.id)
    send_menu(c.message.chat.id)


@bot.callback_query_handler(func=lambda c: c.data == 'prem')
def cb_prem(c):
    if not guard(c):
        return
    bot.answer_callback_query(c.id)
    bot.send_message(c.message.chat.id, PREM_TEXT, reply_markup=premium_kb())


@bot.callback_query_handler(func=lambda c: c.data == 'help')
def cb_help(c):
    bot.answer_callback_query(c.id)
    bot.send_message(
        c.message.chat.id,
        '❓ <b>Как войти в Introgram</b>\n\n'
        '<b>Номер +7:</b> на экране входа выберите Россию, введите номер из бота и нажмите «Продолжить». '
        'Затем введите <b>ключ входа</b> из бота.\n\n'
        '<b>Номер +888:</b> выберите «Anonymous Numbers +888», введите 8 цифр номера, затем ключ входа.\n\n'
        '<b>Premium:</b> Профиль → кнопка ⭐ → поле «Код из бота» → «Активировать».\n\n'
        'Ключи и коды никому не показывайте. Ключ входа бот присылает один раз и не хранит: сохраните его. '
        'Номера и коды Premium есть в «Мои номера и коды».',
        reply_markup=back_kb())


@bot.callback_query_handler(func=lambda c: c.data == 'mine')
def cb_mine(c):
    bot.answer_callback_query(c.id)
    u = user(c.from_user.id)
    lines = []
    if u['n7']:
        lines.append(f"📱 <b>{fmt7(u['n7']['num'])}</b>")
    for n in u['n888']:
        lines.append(f"🔢 <b>{fmt888(n['num'])}</b>")
    for p in u['prem']:
        lines.append(f"💎 Premium {PLANS[p['plan']][0]}: <code>{p['code']}</code>")
    if u['n7'] or u['n888']:
        lines.append('🔒 Ключи входа бот не хранит. Ключ есть в сообщении, которое пришло при выдаче номера.')
    text = '🎟 <b>Ваши покупки</b>\n\n' + '\n\n'.join(lines) if lines else 'Пока пусто. Возьмите бесплатный номер +7 или подключите Premium.'
    bot.send_message(c.message.chat.id, text, reply_markup=back_kb())


@bot.callback_query_handler(func=lambda c: c.data == 'free7')
def cb_free7(c):
    if not guard(c):
        return
    u = user(c.from_user.id)
    left = FREE_COOLDOWN - (time.time() - u['free_t'])
    if left > 0:
        bot.answer_callback_query(c.id, f'Новый номер можно получить через {int(left // 3600) + 1} ч.', show_alert=True)
        return
    bot.answer_callback_query(c.id, 'Регистрирую номер…')
    try:
        d, key = issue_number('7')
    except Exception as ex:
        report_error('Не удалось выдать номер +7', ex)
        bot.send_message(c.message.chat.id, '⚠️ Нет связи с базой Introgram. Попробуйте позже.', reply_markup=back_kb())
        return
    # сначала отправляем: ключ нигде не хранится, повторно показать его будет нельзя
    bot.send_message(
        c.message.chat.id,
        f'✅ Номер зарегистрирован в Introgram:\n\n📱 <b>{fmt7(d)}</b>\n🔑 Ключ входа: <code>{key}</code>\n\n'
        'Введите номер на экране входа, а в поле кода — этот ключ. Сохраните ключ сейчас: бот его не хранит, а без него в аккаунт не войти.',
        reply_markup=back_kb())
    u['n7'] = {'num': d, 't': int(time.time())}
    u['free_t'] = time.time()
    save_db()


def item_name(item):
    if item.startswith('prem:'):
        name, price, _ = PLANS[item[5:]]
        return f'Introgram Premium — {name}', price
    return 'Номер +888 для Introgram', PRICE_888


def new_order_id():
    while True:
        oid = ''.join(secrets.choice(PAL) for _ in range(5))
        if oid not in db['orders']:
            return oid


def create_order(chat_id, tg_user, item, app_user=''):
    uid = tg_user.id
    title, price = item_name(item)
    oid = new_order_id()
    db['orders'][oid] = {'uid': uid, 'chat': chat_id, 'item': item, 'app_user': app_user,
                         'tg': tg_user.username or '', 'status': 'new', 't': int(time.time())}
    save_db()
    text = f'Оплата за {title} ({price} ⭐). Заказ #{oid}'
    if app_user:
        text += f', аккаунт Introgram @{app_user}'
    url = f'https://t.me/{SELLER}?text=' + urllib.parse.quote(text)
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(f'💬 Написать @{SELLER} и оплатить', url=url))
    kb.add(InlineKeyboardButton('❌ Отменить заказ', callback_data=f'ocancel_{oid}'))
    bot.send_message(
        chat_id,
        f'🧾 <b>Заказ #{oid}</b>\n{H(title)} — <b>{price} ⭐</b>\n\n'
        f'1. Нажмите кнопку ниже — откроется чат с продавцом @{SELLER} с готовым сообщением, отправьте его.\n'
        '2. Оплатите заказ так, как скажет продавец.\n'
        f'3. После подтверждения оплаты я сам пришлю сюда {"код Premium" if item.startswith("prem:") else "номер и ключ входа"}.\n\n'
        f'Если сообщение не подставилось, скопируйте его:\n<code>{H(text)}</code>',
        reply_markup=kb)
    for a in ADMIN_IDS:
        try:
            who = f'@{tg_user.username}' if tg_user.username else f'id {uid}'
            bot.send_message(a, f'🆕 Заказ <b>#{oid}</b>: {H(title)}, {price} ⭐\nПокупатель: {H(who)}'
                                f'{", Introgram @" + H(app_user) if app_user else ""}\n\n'
                                f'После оплаты: <code>/ok {oid}</code>\nОтменить: <code>/no {oid}</code>')
        except Exception:
            pass


def fulfill(oid):
    o = db['orders'][oid]
    u = user(o['uid'])
    if o['item'].startswith('prem:'):
        pid = o['item'][5:]
        code = premium_code(pid)
        bucket, record = 'prem', {'code': code, 'plan': pid, 't': int(time.time()), 'order': oid}
        msg = (f'✅ Оплата заказа #{oid} подтверждена! Спасибо 💜\n\n'
               f'💎 Ваш код Introgram Premium ({PLANS[pid][0]}):\n\n<code>{code}</code>\n\n'
               'Откройте Introgram → <b>Профиль → ⭐ Premium</b>, вставьте код в поле «Код из бота» и нажмите «Активировать». '
               'Код одноразовый, срок добавится к текущей подписке.')
        res = 'код Premium'
    else:
        d, key = issue_number('888')
        bucket, record = 'n888', {'num': d, 't': int(time.time()), 'order': oid}
        msg = (f'✅ Оплата заказа #{oid} подтверждена!\n\n🔢 Ваш номер: <b>{fmt888(d)}</b>\n🔑 Ключ входа: <code>{key}</code>\n\n'
               'На экране входа выберите «Anonymous Numbers +888», введите цифры номера и этот ключ.')
        res = 'номер +888 и ключ входа'
    bot.send_message(o['chat'], msg, reply_markup=back_kb())  # если не дошло, заказ остаётся открытым
    u[bucket].append(record)
    o['status'] = 'done'
    o['done_t'] = int(time.time())
    save_db()
    return res


@bot.callback_query_handler(func=lambda c: c.data.startswith('pay_prem_'))
def cb_pay_prem(c):
    if not guard(c):
        return
    pid = c.data.rsplit('_', 1)[1]
    bot.answer_callback_query(c.id)
    if pid in PLANS:
        create_order(c.message.chat.id, c.from_user, 'prem:' + pid)


@bot.callback_query_handler(func=lambda c: c.data == 'buy888')
def cb_buy888(c):
    if not guard(c):
        return
    bot.answer_callback_query(c.id)
    create_order(c.message.chat.id, c.from_user, 'n888')


@bot.callback_query_handler(func=lambda c: c.data.startswith('ocancel_'))
def cb_order_cancel(c):
    oid = c.data.split('_', 1)[1]
    o = db['orders'].get(oid)
    if not o or o['uid'] != c.from_user.id or o['status'] != 'new':
        return bot.answer_callback_query(c.id, 'Этот заказ уже нельзя отменить', show_alert=True)
    o['status'] = 'cancelled'
    save_db()
    bot.answer_callback_query(c.id, 'Заказ отменён')
    bot.send_message(c.message.chat.id, f'Заказ #{oid} отменён.', reply_markup=back_kb())


def is_admin(m):
    return m.from_user.id in ADMIN_IDS


@bot.message_handler(commands=['ok'], func=is_admin)
def cmd_ok(m):
    parts = m.text.split()
    oid = parts[1].upper().lstrip('#') if len(parts) > 1 else ''
    o = db['orders'].get(oid)
    if not o:
        return bot.send_message(m.chat.id, 'Заказ не найден. Формат: /ok НОМЕР (список: /orders)')
    if o['status'] != 'new':
        return bot.send_message(m.chat.id, f'Заказ #{oid} уже {"выполнен" if o["status"] == "done" else "отменён"}.')
    try:
        res = fulfill(oid)
    except Exception as ex:
        logging.error('Не удалось выдать заказ %s: %s', oid, ex, exc_info=ex)
        return bot.send_message(m.chat.id, f'⚠️ Не удалось выдать товар: {H(str(ex))}. {H(explain(ex))} Попробуйте /ok {oid} ещё раз.')
    bot.send_message(m.chat.id, f'✅ Заказ #{oid} выполнен, покупатель получил {H(res)}.')


@bot.message_handler(commands=['no'], func=is_admin)
def cmd_no(m):
    parts = m.text.split()
    oid = parts[1].upper().lstrip('#') if len(parts) > 1 else ''
    o = db['orders'].get(oid)
    if not o or o['status'] != 'new':
        return bot.send_message(m.chat.id, 'Нет такого открытого заказа.')
    o['status'] = 'cancelled'
    save_db()
    try:
        bot.send_message(o['chat'], f'Заказ #{oid} отменён продавцом. Если это ошибка, напишите @{SELLER}.')
    except Exception:
        pass
    bot.send_message(m.chat.id, f'Заказ #{oid} отменён.')


@bot.message_handler(commands=['orders'], func=is_admin)
def cmd_orders(m):
    new = [(k, o) for k, o in db['orders'].items() if o['status'] == 'new']
    if not new:
        return bot.send_message(m.chat.id, 'Открытых заказов нет.')
    lines = []
    for k, o in new[-30:]:
        title, price = item_name(o['item'])
        who = '@' + o['tg'] if o['tg'] else 'id ' + str(o['uid'])
        lines.append(f'<b>#{k}</b> — {H(title)}, {price} ⭐, {H(who)}  → <code>/ok {k}</code>')
    bot.send_message(m.chat.id, '🧾 Ждут оплаты:\n\n' + '\n'.join(lines))


@bot.message_handler(commands=['stats'], func=is_admin)
def cmd_stats(m):
    done = [o for o in db['orders'].values() if o['status'] == 'done']
    stars = sum(item_name(o['item'])[1] for o in done)
    prem = sum(1 for o in done if o['item'].startswith('prem:'))
    free = sum(1 for u in db['users'].values() if u.get('n7'))
    opened = sum(1 for o in db['orders'].values() if o['status'] == 'new')
    bot.send_message(m.chat.id, f'📊 Пользователей: {len(db["users"])}\nБесплатных +7: {free}\n'
                                f'Premium продано: {prem}\nНомеров +888: {len(done) - prem}\n'
                                f'Выручка: {stars} ⭐\nЖдут оплаты: {opened}')


@bot.message_handler(commands=['code'], func=is_admin)
def cmd_code(m):
    parts = m.text.split()
    pid = parts[1].upper() if len(parts) > 1 else '1'
    cnt = min(25, int(parts[2])) if len(parts) > 2 and parts[2].isdigit() else 1
    if pid not in PLANS:
        return bot.send_message(m.chat.id, 'Формат: /code 1|3|Y [количество]')
    codes = [premium_code(pid) for _ in range(cnt)]
    bot.send_message(m.chat.id, f'💎 Premium {PLANS[pid][0]}:\n' + '\n'.join(f'<code>{c}</code>' for c in codes))


@bot.message_handler(commands=['owner'], func=is_admin)
def cmd_owner(m):
    path = 'issued/77770505'  # номер владельца +888 7777 0505
    try:
        if fb('GET', path) is not None:
            return bot.send_message(m.chat.id, 'Ключ владельца уже создан. Если вы его потеряли или не создавали, '
                                               f'удалите запись {path} в консоли Firebase и отправьте /owner снова.')
        key = gen_key()
        fb('PUT', path, {'h': key_hash(key), 't': int(time.time() * 1000)})
    except Exception as ex:
        return bot.send_message(m.chat.id, f'⚠️ Не удалось создать ключ. {H(explain(ex))}')
    bot.send_message(m.chat.id, f'👑 Номер владельца: <b>{fmt888("77770505")}</b>\n🔑 Ключ входа: <code>{key}</code>\n\n'
                                'Сохраните ключ сейчас: бот его не хранит.')


@bot.message_handler(commands=['admin'], func=is_admin)
def cmd_admin(m):
    bot.send_message(m.chat.id, '/orders — заказы, ждущие оплаты\n/ok НОМЕР — оплата получена, выдать товар\n'
                                '/no НОМЕР — отменить заказ\n/code 1|3|Y [кол-во] — бесплатные коды Premium\n/stats — статистика\n'
                                '/owner — ключ для номера владельца')


@bot.message_handler(func=lambda m: True)
def fallback(m):
    send_menu(m.chat.id)


if __name__ == '__main__':
    print('Бот Introgram запущен…')
    check_db()
    print("Открытый ключ для index.html:\nconst PPUB='%s';" % public_key())
    if not ADMIN_IDS:
        print('ВНИМАНИЕ: админы не заданы, команды /ok и /code не работают. Впишите свой Telegram ID в admins.txt')
    bot.infinity_polling(skip_pending=True)
