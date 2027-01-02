/*
 * Ravelli - telecommande 868,3 MHz pour poele a granules Ravelli R-Evolution 9.
 *
 * La liaison est de l'UART 4800 8N1 brut en 2-FSK (voir findings/frame_format.md) :
 *   porteuse ton bas 40 ms | 55 55 | repos | BC len 21 AE <payload> CRC16/XMODEM
 * Le poele repond 60 a 90 ms plus tard par CB len 11 AE <payload> CRC.
 *
 * Seules les commandes utilisateur sont emises (consigne, puissance, marche/arret).
 * Marche/arret est une BASCULE cote poele : apres confirmation a l'ecran elle part
 * quel que soit l'etat du poele (choix du proprietaire). Sans accuse de reception
 * elle n'est reemise que si le statut relu prouve qu'elle n'a pas ete recue.
 * Elle sert aussi a acquitter une alarme.
 */
#include <furi.h>
#include <furi_hal.h>
#include <gui/gui.h>
#include <input/input.h>
#include <toolbox/level_duration.h>

#define TAG "Ravelli"

/* Ce Flipper emet 7,5 kHz au-dessus de la frequence programmee (mesure NESDR du
 * 2026-12-28 : 13 kHz au-dessus du poele, contre ~6 kHz pour le palmaire). On vise
 * la position du palmaire. A remesurer sur un autre Flipper. */
#define FREQ_HZ      868292700UL
#define ADDR         0xAE
#define LEAD_MS      40 /* porteuse ton bas avant la salve */
#define GAP_US       3400 /* repos entre 55 55 et la trame */
#define RX_WINDOW_MS 250
#define MAX_RUNS     200
#define POLL_MS      30000 /* releve automatique */
#define SETTINGS_MS  300000 /* relecture des reglages */
#define PEND_MS      900 /* pause avant l'envoi d'une consigne modifiee */
#define CONSIGNE_MIN 7
#define CONSIGNE_MAX 41
#define MENU_ITEMS   6
#define MENU_ROWS    4 /* lignes visibles */
/* #define DUMP_END 0x20 */ /* diagnostic : releve 00..1F au demarrage (rien ne repond au-dela) */

/* CC1101 : 2-FSK, 4800 bauds, deviation 22,2 kHz, filtre 102 kHz, serie asynchrone.
 * Format : paires registre/valeur, 00 00, puis table PA (8 octets). */
static const uint8_t ravelli_preset[] = {
    0x02, 0x0D, /* IOCFG0   : donnees serie sur GDO0 */
    0x03, 0x07, /* FIFOTHR  */
    0x08, 0x32, /* PKTCTRL0 : mode serie asynchrone, pas de CRC */
    0x0B, 0x06, /* FSCTRL1  */
    0x14, 0x00, /* MDMCFG0  */
    0x13, 0x02, /* MDMCFG1  */
    0x12, 0x04, /* MDMCFG2  : 2-FSK, pas de synchro */
    0x11, 0x83, /* MDMCFG3  : 4800 bauds (mantisse) */
    0x10, 0xC7, /* MDMCFG4  : filtre 102 kHz, 4800 bauds (exposant) */
    0x15, 0x36, /* DEVIATN  : 22,2 kHz */
    0x18, 0x18, /* MCSM0    */
    0x19, 0x16, /* FOCCFG   */
    0x1D, 0x91, /* AGCCTRL0 */
    0x1C, 0x00, /* AGCCTRL1 */
    0x1B, 0x07, /* AGCCTRL2 */
    0x20, 0xFB, /* WORCTRL  */
    0x22, 0x10, /* FREND0   */
    0x21, 0x56, /* FREND1   */
    0x00, 0x00,
    0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

typedef struct {
    bool level;
    uint32_t us;
} Run;

typedef struct {
    bool valid;
    uint8_t ambiante, statut, code2, ventil_appl, puiss_appl; /* code2 : adresse 0A */
    uint16_t rpm, fumees;
    uint8_t t_sk2; /* demi-degres */
    bool has_consigne, has_puissance, has_ventil, has_pellets, has_air;
    uint8_t consigne, puissance, ventil; /* ventil : 0..5, 6 = auto */
    uint8_t pellets, air; /* corrections du menu utilisateur : 0..10 pour -5..+5 */
} StoveState;

typedef enum {
    ScreenMain,
    ScreenDetails,
    ScreenMenu,
    ScreenConfirm,
} Screen;

enum { ConfirmOff, ConfirmOn, ConfirmAck, ConfirmAny };

typedef struct {
    FuriMessageQueue* queue;
    FuriMutex* mutex;
    ViewPort* vp;
    FuriStreamBuffer* rx_stream;
    /* emission */
    Run runs[MAX_RUNS];
    size_t n_runs, run_pos;
    /* reception */
    uint8_t rx[96];
    size_t rx_len;
    int8_t bitpos; /* -1 = repos, 0..7 = donnees, 8 = stop */
    uint8_t cur;
    /* affichage */
    StoveState st;
    Screen screen;
    uint8_t confirm; /* libelle de la confirmation */
    bool confirm_read; /* statut lu avec succes avant la confirmation */
    bool tx_allowed;
    bool busy; /* echange radio en cours */
    char msg[32];
    uint32_t last_ok, last_poll, last_settings; /* ticks (ms) */
    int pend_consigne; /* consigne en cours de saisie, -1 = aucune */
    uint32_t pend_tick;
    int menu_sel, menu_puiss, menu_vent, menu_pel, menu_air;
} App;

/* ------------------------------------------------------------------ protocole */

static uint16_t crc16_xmodem(const uint8_t* d, size_t n) {
    uint16_t crc = 0;
    while(n--) {
        crc ^= (uint16_t)(*d++) << 8;
        for(int i = 0; i < 8; i++) crc = (crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1;
    }
    return crc;
}

static size_t build_frame(const uint8_t* payload, size_t n, uint8_t* out) {
    out[0] = 0xBC;
    out[1] = n + 4;
    out[2] = 0x21;
    out[3] = ADDR;
    memcpy(&out[4], payload, n);
    uint16_t crc = crc16_xmodem(&out[2], n + 2);
    out[4 + n] = crc >> 8;
    out[5 + n] = crc & 0xFF;
    return n + 6;
}

/* Releve sur deux alarmes (AL 05 -> statut 23, AL 07 -> statut 25) :
 * statut = 18 + numero d'alarme. Renvoie 0 hors alarme. */
static uint8_t statut_num_alarme(uint8_t s) {
    return (s >= 0x13 && s <= 0x24) ? (uint8_t)(s - 0x12) : 0;
}

/* Titres du manuel R-Evolution 7-9 (rev. 1, 26/03/2018), abreges pour l'ecran. */
static const char* alarme_txt(uint8_t n) {
    switch(n) {
    case 1:
        return "Black-out";
    case 2:
        return "Sonde fumee";
    case 3:
        return "Surchauffe";
    case 4:
        return "Extracteur";
    case 5:
        return "Echec allum.";
    case 6:
        return "Pellet fini";
    case 7:
        return "Thermique";
    case 8:
        return "Depression";
    case 12:
        return "Tours extr.";
    case 14:
        return "Phase vis";
    case 15:
        return "Triac vis";
    case 17:
        return "No flux";
    case 19:
        return "Nettoyeur";
    default:
        return "";
    }
}

static const char* statut_txt(uint8_t s) {
    static char al[24];
    uint8_t n = statut_num_alarme(s);
    if(n) {
        snprintf(al, sizeof(al), "AL %02u %s", n, alarme_txt(n));
        return al;
    }
    switch(s) {
    case 0x00:
        return "Arret";
    case 0x01:
        return "Attente demarrage";
    case 0x02:
        return "Attente granules";
    case 0x03:
        return "Allumage";
    case 0x05:
        return "Flamme presente";
    case 0x06:
        return "Travail";
    case 0x07:
        return "Nettoyage brasier";
    case 0x08:
        return "Extinction";
    case 0x09:
        return "Eco";
    case 0x0A:
        return "ALARME";
    case 0x0B:
        return "Modulation";
    case 0x11:
        return "Entree en eco";
    case 0x12:
        return "Pre-entree en eco";
    default:
        return "Statut inconnu";
    }
}

static bool statut_en_marche(uint8_t s) {
    return s == 0x01 || s == 0x02 || s == 0x03 || s == 0x05 || s == 0x06 || s == 0x07 || s == 0x09 ||
           s == 0x0B || s == 0x11 || s == 0x12;
}

/* En alarme, la meme bascule 07 01 (« off » du palmaire) acquitte l'alarme. */
static bool statut_alarme(uint8_t s) {
    return s == 0x0A || statut_num_alarme(s) != 0;
}

/* ------------------------------------------------------------------ emission */

/* Ajoute des bits a la suite ; polarite radio : start = ton haut, donnees
 * inversees poids faible d'abord, stop/repos = ton bas. Durees par arrondi
 * cumule sur 208,33 us par bit. */
static void runs_add(App* app, bool level, uint32_t us) {
    if(app->n_runs && app->runs[app->n_runs - 1].level == level) {
        app->runs[app->n_runs - 1].us += us;
    } else if(app->n_runs < MAX_RUNS) {
        app->runs[app->n_runs].level = level;
        app->runs[app->n_runs].us = us;
        app->n_runs++;
    }
}

static void runs_add_bytes(App* app, const uint8_t* d, size_t n) {
    uint32_t k = 0, t0 = 0;
    for(size_t i = 0; i < n; i++) {
        for(int b = 0; b < 10; b++) {
            bool level = (b == 0) ? true : (b == 9) ? false : !((d[i] >> (b - 1)) & 1);
            k++;
            uint32_t t1 = (k * 625 + 1) / 3; /* k * 208,33 us */
            runs_add(app, level, t1 - t0);
            t0 = t1;
        }
    }
}

static LevelDuration tx_yield(void* ctx) {
    App* app = ctx;
    if(app->run_pos >= app->n_runs) return level_duration_reset();
    Run* r = &app->runs[app->run_pos++];
    return level_duration_make(r->level, r->us);
}

static bool radio_tx(App* app, const uint8_t* frame, size_t len) {
    static const uint8_t sync[2] = {0x55, 0x55};
    app->n_runs = 0;
    app->run_pos = 0;
    runs_add_bytes(app, sync, 2);
    runs_add(app, false, GAP_US);
    runs_add_bytes(app, frame, len);
    runs_add(app, false, 1000);

    /* Porteuse sur le ton bas avant la salve : le generateur asynchrone ignore
     * un premier niveau bas, on la tient donc a la main. */
    furi_hal_gpio_init(&gpio_cc1101_g0, GpioModeOutputPushPull, GpioPullNo, GpioSpeedLow);
    furi_hal_gpio_write(&gpio_cc1101_g0, false);
    if(!furi_hal_subghz_tx()) {
        furi_hal_gpio_init(&gpio_cc1101_g0, GpioModeAnalog, GpioPullNo, GpioSpeedLow);
        return false;
    }
    furi_delay_ms(LEAD_MS);
    if(!furi_hal_subghz_start_async_tx(tx_yield, app)) {
        furi_hal_subghz_idle();
        furi_hal_gpio_init(&gpio_cc1101_g0, GpioModeAnalog, GpioPullNo, GpioSpeedLow);
        return false;
    }
    uint32_t deadline = furi_get_tick() + furi_ms_to_ticks(500);
    while(!furi_hal_subghz_is_async_tx_complete() && furi_get_tick() < deadline) furi_delay_ms(1);
    furi_hal_subghz_stop_async_tx();
    return true;
}

/* ------------------------------------------------------------------ reception */

static void rx_capture(bool level, uint32_t duration, void* ctx) {
    App* app = ctx;
    LevelDuration ld = level_duration_make(level, duration);
    furi_stream_buffer_send(app->rx_stream, &ld, sizeof(ld), 0);
}

static void uart_feed(App* app, bool bit) {
    if(app->bitpos < 0) {
        if(bit) {
            app->bitpos = 0;
            app->cur = 0;
        }
    } else if(app->bitpos < 8) {
        if(!bit) app->cur |= 1 << app->bitpos;
        app->bitpos++;
    } else {
        if(!bit && app->rx_len < sizeof(app->rx)) app->rx[app->rx_len++] = app->cur;
        app->bitpos = -1;
    }
}

/* Cherche dans les octets recus (bruit compris) une reponse valide a `req`. */
static size_t find_response(App* app, const uint8_t* req, size_t req_len, uint8_t* out, size_t out_max) {
    size_t k = req_len < 3 ? req_len : 3;
    for(size_t i = 0; i + 2 < app->rx_len; i++) {
        if(app->rx[i] != 0xCB) continue;
        size_t len = app->rx[i + 1];
        if(len < 4 + k || i + 2 + len > app->rx_len) continue;
        const uint8_t* body = &app->rx[i + 2];
        if(body[0] != 0x11 || body[1] != ADDR) continue;
        uint16_t crc = crc16_xmodem(body, len - 2);
        if(body[len - 2] != (crc >> 8) || body[len - 1] != (crc & 0xFF)) continue;
        if(memcmp(&body[2], req, k) != 0) continue;
        size_t n = len - 4;
        if(n > out_max) continue;
        memcpy(out, &body[2], n);
        return n;
    }
    return 0;
}

static size_t radio_rx(App* app, const uint8_t* req, size_t req_len, uint8_t* out, size_t out_max) {
    app->rx_len = 0;
    app->bitpos = -1;
    furi_stream_buffer_reset(app->rx_stream);
    furi_hal_subghz_flush_rx();
    furi_hal_subghz_start_async_rx(rx_capture, app);
    size_t n = 0;
    uint32_t deadline = furi_get_tick() + furi_ms_to_ticks(RX_WINDOW_MS);
    while(furi_get_tick() < deadline && n == 0) {
        LevelDuration ld;
        bool got = false;
        while(furi_stream_buffer_receive(app->rx_stream, &ld, sizeof(ld), 5) == sizeof(ld)) {
            uint32_t bits = (level_duration_get_duration(ld) + 104) / 208;
            if(bits > 12) bits = 12;
            bool level = level_duration_get_level(ld);
            while(bits--) uart_feed(app, level);
            got = true;
            if(furi_get_tick() >= deadline) break;
        }
        if(got || app->rx_len) {
            /* un long silence termine l'octet en cours */
            n = find_response(app, req, req_len, out, out_max);
        }
    }
    furi_hal_subghz_stop_async_rx();
    return n;
}

static void radio_begin(void) {
    furi_hal_power_suppress_charge_enter();
    furi_hal_subghz_reset();
    furi_hal_subghz_idle();
    furi_hal_subghz_load_custom_preset(ravelli_preset);
    furi_hal_subghz_set_frequency_and_path(FREQ_HZ);
}

static void radio_end(void) {
    furi_hal_subghz_idle();
    furi_hal_subghz_sleep();
    furi_hal_power_suppress_charge_exit();
}

/* Envoie une requete ; renvoie la longueur du payload de reponse (0 = rien). */
static size_t query(App* app, const uint8_t* req, size_t req_len, uint8_t* out, size_t out_max, int tries) {
    uint8_t frame[24];
    size_t flen = build_frame(req, req_len, frame);
    for(int t = 0; t < tries; t++) {
        if(!radio_tx(app, frame, flen)) return 0;
        size_t n = radio_rx(app, req, req_len, out, out_max);
        if(n) return n;
        furi_delay_ms(150);
    }
    return 0;
}

/* ------------------------------------------------------------------ poele */

static bool read_reg(App* app, uint8_t reg, uint8_t* val) {
    uint8_t req[3] = {0x01, 0x00, reg}, r[16];
    if(query(app, req, 3, r, sizeof(r), 3) != 7) return false;
    *val = r[6]; /* 01 00 RR <?> <min> <max> <valeur> */
    return true;
}

/* Memoire 00..0A et 10..17 : mesures, statut et second code (2 echanges). */
static bool read_mem(App* app, StoveState* st) {
    uint8_t r[16];
    static const uint8_t m0[3] = {0x10, 0x00, 0x0B}, m1[3] = {0x10, 0x10, 0x08};
    if(query(app, m0, 3, r, sizeof(r), 3) != 14) return false;
    st->ambiante = r[3];
    st->code2 = r[13];
    st->rpm = r[6] | (r[7] << 8);
    st->fumees = r[8] | (r[9] << 8);
    st->statut = r[10];
    if(query(app, m1, 3, r, sizeof(r), 3) != 11) return false;
    st->t_sk2 = r[5];
    st->ventil_appl = r[6];
    st->puiss_appl = r[9];
    return true;
}

/* Reglages (3 echanges) ; un reglage illisible garde sa valeur precedente. */
static void read_settings(App* app, StoveState* st) {
    uint8_t v;
    if(read_reg(app, 0x53, &v)) st->consigne = v, st->has_consigne = true;
    if(read_reg(app, 0x52, &v)) st->puissance = v, st->has_puissance = true;
    if(read_reg(app, 0x58, &v)) st->ventil = v, st->has_ventil = true;
    if(read_reg(app, 0x5C, &v)) st->pellets = v, st->has_pellets = true;
    if(read_reg(app, 0x5D, &v)) st->air = v, st->has_air = true;
}

static bool write_reg(App* app, uint8_t reg, uint8_t val) {
    uint8_t req[4] = {0x02, 0x00, reg, val}, r[16];
    return query(app, req, 4, r, sizeof(r), 3) == 4 && memcmp(req, r, 4) == 0;
}

/* Releve de diagnostic : memoire 00..DUMP_END par blocs de 16, sans affichage
 * (a decoder a la cle SDR). Lecture seule. */
#ifdef DUMP_END
static void do_dump(App* app) {
    uint8_t r[24];
    radio_begin();
    for(unsigned a = 0; a < DUMP_END; a += 16) {
        uint8_t req[3] = {0x10, (uint8_t)a, 0x10};
        query(app, req, 3, r, sizeof(r), 2);
        furi_delay_ms(120);
    }
    radio_end();
}
#endif

/* ------------------------------------------------------------------ operations */

static void set_msg(App* app, const char* m) {
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    strlcpy(app->msg, m, sizeof(app->msg));
    furi_mutex_release(app->mutex);
    view_port_update(app->vp);
}

static void set_busy(App* app, bool busy) {
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    app->busy = busy;
    furi_mutex_release(app->mutex);
    view_port_update(app->vp);
}

/* Releve du poele. `settings` : relire aussi consigne, puissance, ventilation. */
static void do_poll(App* app, bool settings, const char* done) {
    StoveState st = app->st; /* seul ce fil ecrit app->st */
    set_busy(app, true);
    radio_begin();
    bool ok = read_mem(app, &st);
    if(ok && settings) read_settings(app, &st);
    radio_end();
    uint32_t now = furi_get_tick();
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    app->last_poll = now;
    if(ok) {
        st.valid = true;
        app->st = st;
        app->last_ok = now;
        if(settings) app->last_settings = now;
    }
    app->busy = false;
    furi_mutex_release(app->mutex);
    set_msg(app, ok ? done : "Pas de reponse du poele");
    furi_message_queue_reset(app->queue); /* appuis faits pendant la radio : ignores */
}

static void do_write(App* app, uint8_t reg, uint8_t val, const char* okmsg) {
    set_busy(app, true);
    radio_begin();
    bool ok = write_reg(app, reg, val);
    radio_end();
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    if(ok) {
        if(reg == 0x53) app->st.consigne = val, app->st.has_consigne = true;
        if(reg == 0x52) app->st.puissance = val, app->st.has_puissance = true;
        if(reg == 0x58) app->st.ventil = val, app->st.has_ventil = true;
        if(reg == 0x5C) app->st.pellets = val, app->st.has_pellets = true;
        if(reg == 0x5D) app->st.air = val, app->st.has_air = true;
    }
    app->busy = false;
    furi_mutex_release(app->mutex);
    set_msg(app, ok ? okmsg : "Pas d'acquittement");
    furi_message_queue_reset(app->queue);
}

/* Ouvre l'ecran de confirmation, sans echange radio : le libelle vient du dernier
 * releve automatique. A la demande du proprietaire, la commande part quel que
 * soit l'etat du poele. */
static void do_ask_onoff(App* app) {
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    uint8_t s = app->st.statut;
    bool known = app->st.valid && furi_get_tick() - app->last_ok < 3 * POLL_MS;
    app->confirm = !known ? ConfirmAny : s == 0x00 ? ConfirmOn : statut_alarme(s) ? ConfirmAck :
                   statut_en_marche(s) ? ConfirmOff : ConfirmAny;
    app->confirm_read = known;
    app->pend_consigne = -1;
    app->screen = ScreenConfirm;
    furi_mutex_release(app->mutex);
    view_port_update(app->vp);
}

/* Emet la bascule 07 01 tout de suite. Sans accuse de reception, elle n'est
 * reemise que si une relecture du statut prouve qu'elle n'a pas ete recue
 * (statut inchange) : reemettre a l'aveugle annulerait une bascule reussie.
 * Le releve de controle est programme 2 s plus tard. */
static void do_onoff(App* app) {
    static const uint8_t toggle[2] = {0x07, 0x01}, rd[3] = {0x10, 0x07, 0x01};
    uint8_t r[16];
    uint8_t before = app->st.statut;
    bool known = app->confirm_read;
    bool ack = false, taken = false;
    int sent = 0;
    app->screen = ScreenMain;
    set_busy(app, true);
    radio_begin();
    while(sent < 3) {
        sent++;
        ack = query(app, toggle, 2, r, sizeof(r), 1) >= 2;
        if(ack || !known) break;
        furi_delay_ms(150);
        if(query(app, rd, 3, r, sizeof(r), 3) != 4) break; /* statut illisible : on n'insiste pas */
        if(r[3] != before) {
            taken = true; /* recue, c'est l'accuse qui s'est perdu */
            break;
        }
    }
    radio_end();
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    app->busy = false;
    app->last_poll = furi_get_tick() - POLL_MS + 2000;
    furi_mutex_release(app->mutex);
    char m[32];
    if(ack)
        snprintf(m, sizeof(m), sent > 1 ? "Acquittee (%d envois)" : "Commande acquittee", sent);
    else if(taken)
        strlcpy(m, "Commande prise en compte", sizeof(m));
    else
        snprintf(m, sizeof(m), "Sans reponse (%d envoi%s)", sent, sent > 1 ? "s" : "");
    set_msg(app, m);
    furi_message_queue_reset(app->queue);
}

/* ------------------------------------------------------------------ affichage */

static void draw_degc(Canvas* canvas, int x, int y) {
    canvas_draw_circle(canvas, x + 2, y - 12, 1);
    canvas_set_font(canvas, FontSecondary);
    canvas_draw_str(canvas, x + 5, y - 6, "C");
}

static void fmt_vent(char* buf, size_t n, uint8_t v) {
    if(v >= 6)
        strlcpy(buf, "Auto", n);
    else
        snprintf(buf, n, "%u", v);
}

static void draw_main(Canvas* canvas, const App* app, const StoveState* s) {
    char buf[32];
    canvas_draw_line(canvas, 0, 12, 127, 12);
    canvas_draw_line(canvas, 63, 14, 63, 44);

    canvas_set_font(canvas, FontSecondary);
    canvas_draw_str(canvas, 2, 22, "Ambiante");
    canvas_draw_str(canvas, 68, 22, "Consigne");
    if(s->valid) {
        snprintf(buf, sizeof(buf), "%u", s->ambiante);
        canvas_set_font(canvas, FontBigNumbers);
        canvas_draw_str(canvas, 4, 42, buf);
        draw_degc(canvas, 4 + canvas_string_width(canvas, buf), 42);
    }
    if(app->pend_consigne >= 0 || s->has_consigne) {
        bool pend = app->pend_consigne >= 0;
        snprintf(buf, sizeof(buf), "%u", pend ? (unsigned)app->pend_consigne : s->consigne);
        canvas_set_font(canvas, FontBigNumbers);
        int w = canvas_string_width(canvas, buf);
        canvas_draw_str(canvas, 70, 42, buf);
        draw_degc(canvas, 70 + w, 42);
        if(pend) canvas_draw_rframe(canvas, 66, 24, w + 20, 21, 2); /* valeur pas encore envoyee */
    }

    canvas_set_font(canvas, FontSecondary);
    canvas_draw_str(canvas, 0, 54, "Puiss.");
    if(s->has_puissance) {
        for(int i = 0; i < 5; i++) {
            if(i < s->puissance)
                canvas_draw_box(canvas, 30 + i * 8, 48, 6, 6);
            else
                canvas_draw_frame(canvas, 30 + i * 8, 48, 6, 6);
        }
    }
    if(s->has_ventil) {
        char v[8];
        fmt_vent(v, sizeof(v), s->ventil);
        snprintf(buf, sizeof(buf), "Vent. %s", v);
        canvas_draw_str(canvas, 76, 54, buf);
    }
}

static void draw_details(Canvas* canvas, const StoveState* s) {
    char buf[40];
    canvas_draw_line(canvas, 0, 12, 127, 12);
    canvas_set_font(canvas, FontSecondary);
    if(!s->valid) return;
    snprintf(buf, sizeof(buf), "Fumees : %u C", s->fumees);
    canvas_draw_str(canvas, 0, 22, buf);
    snprintf(buf, sizeof(buf), "Extracteur : %u tr/min", s->rpm);
    canvas_draw_str(canvas, 0, 31, buf);
    if(s->has_pellets && s->has_air)
        snprintf(
            buf, sizeof(buf), "T SK %u.%u C  Pel. %+d  Air %+d", s->t_sk2 / 2, (s->t_sk2 & 1) * 5,
            s->pellets - 5, s->air - 5);
    else
        snprintf(buf, sizeof(buf), "T SK : %u.%u C   Amb. : %u C", s->t_sk2 / 2, (s->t_sk2 & 1) * 5, s->ambiante);
    canvas_draw_str(canvas, 0, 40, buf);
    snprintf(buf, sizeof(buf), "P appl. %u  V appl. %u  Code %u/%u", s->puiss_appl, s->ventil_appl, s->statut, s->code2);
    canvas_draw_str(canvas, 0, 49, buf);
}

static void draw_menu(Canvas* canvas, const App* app, const StoveState* s) {
    char buf[40], v[8];
    canvas_set_font(canvas, FontPrimary);
    canvas_draw_str(canvas, 0, 10, "Reglages");
    canvas_set_font(canvas, FontSecondary);
    int top = app->menu_sel < MENU_ROWS ? 0 : app->menu_sel - MENU_ROWS + 1;
    if(top > 0) canvas_draw_str(canvas, 120, 10, "^");
    if(top + MENU_ROWS < MENU_ITEMS) canvas_draw_str(canvas, 120, 63, "v");
    for(int row = 0; row < MENU_ROWS; row++) {
        int i = top + row;
        int y = 22 + row * 10;
        switch(i) {
        case 0:
            snprintf(buf, sizeof(buf), "Puissance        < %u >", app->menu_puiss);
            break;
        case 1:
            fmt_vent(v, sizeof(v), app->menu_vent);
            snprintf(buf, sizeof(buf), "Ventilation      < %s >", v);
            break;
        case 2:
            strlcpy(
                buf,
                statut_alarme(s->statut) ? "Acquitter l'alarme" :
                statut_en_marche(s->statut) ? "Eteindre le poele" : "Allumer le poele",
                sizeof(buf));
            break;
        case 3:
            strlcpy(buf, "Relire maintenant", sizeof(buf));
            break;
        case 4:
            snprintf(buf, sizeof(buf), "Corr. pellets    < %+d >", app->menu_pel - 5);
            break;
        default:
            snprintf(buf, sizeof(buf), "Corr. air        < %+d >", app->menu_air - 5);
            break;
        }
        if(i == app->menu_sel) {
            canvas_draw_box(canvas, 0, y - 8, 118, 10);
            canvas_set_color(canvas, ColorWhite);
        }
        canvas_draw_str(canvas, 3, y, buf);
        canvas_set_color(canvas, ColorBlack);
    }
}

static void draw_cb(Canvas* canvas, void* ctx) {
    App* app = ctx;
    char buf[40];
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    const StoveState* s = &app->st;
    canvas_clear(canvas);
    if(app->screen == ScreenConfirm) {
        canvas_set_font(canvas, FontPrimary);
        canvas_draw_str_aligned(
            canvas, 64, 14, AlignCenter, AlignCenter, app->confirm == ConfirmOn ? "Allumer le poele ?" :
            app->confirm == ConfirmAck ? "Acquitter l'alarme ?" :
            app->confirm == ConfirmOff ? "Eteindre le poele ?" : "Envoyer marche/arret ?");
        canvas_set_font(canvas, FontSecondary);
        if(app->confirm_read)
            snprintf(buf, sizeof(buf), "Statut : %s (%u)", statut_txt(s->statut), s->statut);
        else
            strlcpy(buf, "Statut illisible", sizeof(buf));
        canvas_draw_str_aligned(canvas, 64, 32, AlignCenter, AlignCenter, buf);
        canvas_draw_str_aligned(canvas, 64, 54, AlignCenter, AlignCenter, "OK : confirmer   Retour : annuler");
    } else if(app->screen == ScreenMenu) {
        draw_menu(canvas, app, s);
    } else {
        /* bandeau : statut a gauche, age du dernier releve a droite */
        canvas_set_font(canvas, FontPrimary);
        canvas_draw_str(canvas, 0, 10, s->valid ? statut_txt(s->statut) : "Ravelli");
        canvas_set_font(canvas, FontSecondary);
        if(app->busy) {
            strlcpy(buf, "radio", sizeof(buf));
        } else if(s->valid) {
            uint32_t age = (furi_get_tick() - app->last_ok) / 1000;
            if(age < 100)
                snprintf(buf, sizeof(buf), "%lus", age);
            else
                snprintf(buf, sizeof(buf), "%lumin !", age / 60);
        } else {
            buf[0] = 0;
        }
        canvas_draw_str_aligned(canvas, 127, 10, AlignRight, AlignBottom, buf);

        if(!app->tx_allowed) {
            canvas_draw_str(canvas, 0, 28, "868,3 MHz interdit dans la");
            canvas_draw_str(canvas, 0, 38, "region de ce Flipper.");
        } else if(app->screen == ScreenDetails) {
            draw_details(canvas, s);
        } else {
            draw_main(canvas, app, s);
        }
        canvas_set_font(canvas, FontSecondary);
        if(app->msg[0])
            canvas_draw_str(canvas, 0, 63, app->msg);
        else
            canvas_draw_str(
                canvas, 0, 63, app->screen == ScreenDetails ? "<> retour" : "^v consigne  OK menu  <> etat");
    }
    furi_mutex_release(app->mutex);
}

static void input_cb(InputEvent* ev, void* ctx) {
    App* app = ctx;
    furi_message_queue_put(app->queue, ev, 0);
}

/* ------------------------------------------------------------------ touches */

static void open_menu(App* app) {
    furi_mutex_acquire(app->mutex, FuriWaitForever);
    app->menu_sel = 0;
    app->menu_puiss = app->st.has_puissance ? app->st.puissance : 3;
    app->menu_vent = app->st.has_ventil ? app->st.ventil : 6;
    app->menu_pel = app->st.has_pellets ? app->st.pellets : 5;
    app->menu_air = app->st.has_air ? app->st.air : 5;
    app->pend_consigne = -1;
    app->msg[0] = 0;
    app->screen = ScreenMenu;
    furi_mutex_release(app->mutex);
    view_port_update(app->vp);
}

/* Renvoie false pour quitter l'application. */
static bool handle_input(App* app, const InputEvent* ev) {
    bool is_short = ev->type == InputTypeShort;
    bool step = is_short || ev->type == InputTypeRepeat;

    if(app->screen == ScreenConfirm) {
        if(!is_short) return true;
        if(ev->key == InputKeyOk) {
            do_onoff(app);
        } else if(ev->key == InputKeyBack) {
            app->screen = ScreenMain;
            set_msg(app, "Annule");
        }
        return true;
    }

    if(app->screen == ScreenMenu) {
        furi_mutex_acquire(app->mutex, FuriWaitForever);
        int action = -1;
        if(ev->key == InputKeyBack && is_short) {
            app->screen = ScreenMain;
        } else if(ev->key == InputKeyUp && step) {
            app->menu_sel = (app->menu_sel + MENU_ITEMS - 1) % MENU_ITEMS;
        } else if(ev->key == InputKeyDown && step) {
            app->menu_sel = (app->menu_sel + 1) % MENU_ITEMS;
        } else if((ev->key == InputKeyLeft || ev->key == InputKeyRight) && step) {
            int d = ev->key == InputKeyRight ? 1 : -1;
            if(app->menu_sel == 0 && app->menu_puiss + d >= 1 && app->menu_puiss + d <= 5) app->menu_puiss += d;
            if(app->menu_sel == 1 && app->menu_vent + d >= 0 && app->menu_vent + d <= 6) app->menu_vent += d;
            if(app->menu_sel == 4 && app->menu_pel + d >= 0 && app->menu_pel + d <= 10) app->menu_pel += d;
            if(app->menu_sel == 5 && app->menu_air + d >= 0 && app->menu_air + d <= 10) app->menu_air += d;
        } else if(ev->key == InputKeyOk && is_short) {
            action = app->menu_sel;
        }
        furi_mutex_release(app->mutex);
        view_port_update(app->vp);
        if(action < 0) return true;
        app->screen = ScreenMain;
        if(action == 0)
            do_write(app, 0x52, (uint8_t)app->menu_puiss, "Puissance modifiee");
        else if(action == 1)
            do_write(app, 0x58, (uint8_t)app->menu_vent, "Ventilation modifiee");
        else if(action == 2)
            do_ask_onoff(app);
        else if(action == 4 && app->st.has_pellets)
            do_write(app, 0x5C, (uint8_t)app->menu_pel, "Correction pellets modifiee");
        else if(action == 5 && app->st.has_air)
            do_write(app, 0x5D, (uint8_t)app->menu_air, "Correction air modifiee");
        else if(action == 4 || action == 5)
            set_msg(app, "Reglage pas encore lu");
        else
            do_poll(app, true, "A jour");
        return true;
    }

    /* ecran principal et ecran d'etat */
    if(ev->key == InputKeyBack && is_short) return false;
    if(!app->tx_allowed) return true;
    if((ev->key == InputKeyLeft || ev->key == InputKeyRight) && is_short) {
        app->screen = app->screen == ScreenMain ? ScreenDetails : ScreenMain;
        set_msg(app, "");
    } else if(ev->key == InputKeyOk && ev->type == InputTypeLong) {
        do_ask_onoff(app);
    } else if(ev->key == InputKeyOk && is_short) {
        open_menu(app);
    } else if((ev->key == InputKeyUp || ev->key == InputKeyDown) && step && app->screen == ScreenMain) {
        /* la consigne n'est envoyee qu'apres une pause dans les appuis */
        if(!app->st.has_consigne) {
            set_msg(app, "Consigne pas encore lue");
            return true;
        }
        furi_mutex_acquire(app->mutex, FuriWaitForever);
        int v = (app->pend_consigne >= 0 ? app->pend_consigne : app->st.consigne) +
                (ev->key == InputKeyUp ? 1 : -1);
        if(v >= CONSIGNE_MIN && v <= CONSIGNE_MAX) app->pend_consigne = v;
        app->pend_tick = furi_get_tick();
        app->msg[0] = 0;
        furi_mutex_release(app->mutex);
        view_port_update(app->vp);
    }
    return true;
}

int32_t ravelli_app(void* p) {
    UNUSED(p);
    App* app = malloc(sizeof(App));
    memset(app, 0, sizeof(App));
    app->pend_consigne = -1;
    app->queue = furi_message_queue_alloc(8, sizeof(InputEvent));
    app->mutex = furi_mutex_alloc(FuriMutexTypeNormal);
    app->rx_stream = furi_stream_buffer_alloc(sizeof(LevelDuration) * 1024, sizeof(LevelDuration));
    app->tx_allowed = furi_hal_region_is_frequency_allowed(FREQ_HZ);
    app->vp = view_port_alloc();
    view_port_draw_callback_set(app->vp, draw_cb, app);
    view_port_input_callback_set(app->vp, input_cb, app);
    Gui* gui = furi_record_open(RECORD_GUI);
    gui_add_view_port(gui, app->vp, GuiLayerFullscreen);

    if(app->tx_allowed) do_poll(app, true, "");
#ifdef DUMP_END
    if(app->tx_allowed) do_dump(app);
#endif

    InputEvent ev;
    bool running = true;
    uint32_t last_draw = 0;
    while(running) {
        if(furi_message_queue_get(app->queue, &ev, 100) == FuriStatusOk) running = handle_input(app, &ev);
        if(!running || !app->tx_allowed) continue;
        uint32_t now = furi_get_tick();
        bool watching = app->screen == ScreenMain || app->screen == ScreenDetails;
        if(app->pend_consigne >= 0) {
            if(now - app->pend_tick >= PEND_MS) {
                uint8_t v = (uint8_t)app->pend_consigne;
                furi_mutex_acquire(app->mutex, FuriWaitForever);
                app->pend_consigne = -1;
                furi_mutex_release(app->mutex);
                if(v != app->st.consigne) do_write(app, 0x53, v, "Consigne modifiee");
            }
        } else if(watching && now - app->last_poll >= POLL_MS) {
            /* releve automatique ; les reglages sont relus moins souvent (rapport cyclique 1 %) */
            bool settings = !app->st.has_consigne || now - app->last_settings >= SETTINGS_MS;
            do_poll(app, settings, app->msg);
        }
        if(watching && now - last_draw >= 1000) {
            last_draw = now;
            view_port_update(app->vp); /* age du releve */
        }
    }

    gui_remove_view_port(gui, app->vp);
    furi_record_close(RECORD_GUI);
    view_port_free(app->vp);
    furi_stream_buffer_free(app->rx_stream);
    furi_mutex_free(app->mutex);
    furi_message_queue_free(app->queue);
    free(app);
    return 0;
}
