#!/bin/bash
# Compila o qemu-system-sh4 do IDEmu (placa "cic"): copia src/cic para a árvore do QEMU e roda o ninja.
set -e
Q=${CIC_QEMU:-$HOME/id4-qemu/qemu-11.1.2}
B=${CIC_BUILD:-$HOME/id4-qemu/build}
H=$(cd "$(dirname "$0")" && pwd)
# Windows (shell MSYS2 UCRT64, ver tools/qemu/build-sh4-windows.sh): o executável é qemu-system-sh4.exe. CIC_EXE força o sufixo
# (CIC_EXE= vazio = sem sufixo) e CIC_PYTHON escolhe o Python dos patches; no macOS/Linux nada disto muda
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=.exe ;; *) EXE= ;; esac
EXE=${CIC_EXE-$EXE}
PY=${CIC_PYTHON:-python3}
command -v "$PY" >/dev/null 2>&1 || PY=python
# sed -i portátil (BSD/macOS exige sufixo separado, GNU/Linux não aceita '' separado): grava um .bak e o apaga
sedi() { sed -i.idemu-bak "$@" && rm -f "${@: -1}.idemu-bak"; }
cp "$H"/cic.c "$H"/cic_soc.c "$H"/cic_scif.c "$H"/cic_pci.c "$H"/cic_carmine.c "$H"/cic.h "$H"/cic_carmine.h "$Q/hw/sh4/"
grep -q CONFIG_CIC "$Q/hw/sh4/meson.build" || sedi "s|^hw_arch += {'sh4': sh4_ss}|sh4_ss.add(when: 'CONFIG_CIC', if_true: files('cic.c', 'cic_soc.c', 'cic_scif.c', 'cic_pci.c', 'cic_carmine.c'))\nhw_arch += {'sh4': sh4_ss}|" "$Q/hw/sh4/meson.build"
grep -q cic_carmine.c "$Q/hw/sh4/meson.build" || sedi "s|'cic_pci.c'))|'cic_pci.c', 'cic_carmine.c'))|" "$Q/hw/sh4/meson.build"     # tree patched before the drawing engine existed
grep -q "config CIC" "$Q/hw/sh4/Kconfig" || cat >> "$Q/hw/sh4/Kconfig" <<'EOK'

config CIC
    bool
    default y
    depends on SH4
    select SH_INTC
    select SH_SCI
    select SH_TIMER
    select UNIMP
    select PCI
EOK
# log de exceções com TEA/TRA/EXPEVT (ajuda a depurar o QNX)
grep -q "tea=%08x" "$Q/target/sh4/helper.c" || "$PY" - "$Q/target/sh4/helper.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace('qemu_log("exception 0x%03x [%s] raised\\n",\n                  irq_vector, expname);',
              'qemu_log("exception 0x%03x [%s] raised tea=%08x tra=%x\\n",\n                  irq_vector, expname, env->tea, env->tra);')
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# RTE: a busca da instrução do delay slot de um RTE é privilegiada (o SR já voltou ao modo usuário); sem isto o get_physical_address dá
# "Unauthorized access" quando a página do kernel não está no TLB do softmmu e o processo morre com SIGSEGV (ip = o RTE, ref = o delay slot)
grep -q cic_sr_user "$Q/target/sh4/helper.c" || "$PY" - "$Q/target/sh4/helper.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
helper = """/* cic: a busca de instrução do delay slot de um RTE é feita em modo privilegiado mesmo com o SR já restaurado (modo usuário) */
static inline bool cic_sr_user(CPUSH4State *env, MMUAccessType t)
{
    return !(env->sr & (1u << SR_MD)) && !(t == MMU_INST_FETCH && (env->flags & TB_FLAG_DELAY_SLOT_RTE));
}

"""
s = s.replace("/* Find the corresponding entry in the right TLB", helper + "/* Find the corresponding entry in the right TLB", 1)
s = s.replace("use_asid = !(env->mmucr & MMUCR_SV) || !(env->sr & (1u << SR_MD));\n\n    if (access_type", "use_asid = !(env->mmucr & MMUCR_SV) || cic_sr_user(env, access_type);\n\n    if (access_type", 1)
s = s.replace("if (!(env->sr & (1u << SR_MD)) && !(matching->pr & 2)) {", "if (cic_sr_user(env, access_type) && !(matching->pr & 2)) {")
s = s.replace("        if (!(env->sr & (1u << SR_MD))\n                && (address < 0xe0000000 || address >= 0xe4000000)) {", "        if (cic_sr_user(env, access_type)\n                && (address < 0xe0000000 || address >= 0xe4000000)) {")
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# PREF em modo privilegiado carrega a TLB (no hardware pode gerar TLB miss). O handler de instrução ilegal do procnto faz "pref @spc"
# antes de recarregar SSR/SPC/banco 1 e depois lê a instrução em SPC; sem o pref o TLB miss acontece dentro dessa janela, o handler de TLB
# usa o banco 1 como rascunho, r1 vira lixo e o processo morre com SIGSEGV ip=88009162 (era o crash aleatório do devc-sersci)
grep -q "cic: PREF" "$Q/target/sh4/translate.c" || "$PY" - "$Q/target/sh4/translate.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace("""    case 0x0083: /* pref @Rn */
        return;""", """    case 0x0083: /* pref @Rn */
        /* cic: PREF */
        if (!IS_USER(ctx)) {
            TCGLabel *skip = gen_new_label();
            TCGv t = tcg_temp_new();
            tcg_gen_brcondi_i32(TCG_COND_GEU, REG(B11_8), 0xe0000000, skip);
            tcg_gen_andi_i32(t, REG(B11_8), 0xc0000000);
            tcg_gen_brcondi_i32(TCG_COND_EQ, t, 0x80000000, skip);
            tcg_gen_qemu_ld_i32(t, REG(B11_8), ctx->memidx, MO_UB);
            gen_set_label(skip);
        }
        return;""", 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# gdbstub: blocos já traduzidos e encadeados (goto_tb) pulam a checagem de breakpoint; ao inserir um breakpoint o cache de
# tradução é esvaziado (sem isso breakpoints reinseridos depois de um passo simples eram perdidos; só afeta depuração)
grep -q "cic: blocos" "$Q/accel/tcg/tcg-accel-ops.c" || "$PY" - "$Q/accel/tcg/tcg-accel-ops.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
old = """            err = cpu_breakpoint_insert(cpu, addr, BP_GDB, NULL);
            if (err) {
                break;
            }
        }
        return err;"""
s = s.replace(old, old.replace("        return err;", "        /* cic: blocos já traduzidos e encadeados (goto_tb) pulam a checagem de breakpoint */\n        tb_flush__exclusive_or_serial();\n        return err;"), 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# hypercall do IDEmu: "trapa #0xC3" com r0 = 0x1DE3xxxx é tratado pela placa (entrada do controlador, ver cic.c) e segue na instrução seguinte
grep -q "sh4_cic_hypercall" "$Q/target/sh4/op_helper.c" || "$PY" - "$Q/target/sh4/op_helper.c" "$Q/target/sh4/cpu.h" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace("""void helper_trapa(CPUSH4State *env, uint32_t tra)
{
""", """/* cic: hypercall do IDEmu (a placa instala o tratador) */
bool (*sh4_cic_hypercall)(CPUSH4State *env);

void helper_trapa(CPUSH4State *env, uint32_t tra)
{
    if (tra == 0xc3 && sh4_cic_hypercall && sh4_cic_hypercall(env)) {
        env->pc += 2;
        cpu_loop_exit(env_cpu(env));
    }
""", 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
h = sys.argv[2]; s = open(h, encoding='utf-8', newline='').read()
i = s.rindex('#endif')
s = s[:i] + "/* cic: hypercall do IDEmu (trapa #0xC3) */\nextern bool (*sh4_cic_hypercall)(CPUSH4State *env);\n\n" + s[i:]
open(h, 'w', encoding='utf-8', newline='').write(s)
EOP
# SH-4A tem movua.l (acesso desalinhado, pode cruzar páginas): wrap 32 bits em vez de abort
grep -q "pointer_wrap = cpu_pointer_wrap_uint32" "$Q/target/sh4/cpu.c" || sedi 's/\.pointer_wrap = cpu_pointer_wrap_notreached/.pointer_wrap = cpu_pointer_wrap_uint32/' "$Q/target/sh4/cpu.c"
# URC (contador aleatório da UTLB) nunca deve alcançar URB: as entradas URB..63 são "fixas" (wired)
grep -q "urc >= urb" "$Q/target/sh4/helper.c" || "$PY" - "$Q/target/sh4/helper.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace('if ((urb > 0 && urc > urb) || urc > (UTLB_SIZE - 1))', 'if ((urb > 0 && urc >= urb) || urc > (UTLB_SIZE - 1))')
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# SH7785 no modo de endereçamento de 32 bits: o PPN da UTLB vai até o bit 31 (o QEMU corta em 29 bits e joga a janela PCI em 0x1bxxxxxx)
grep -q "cic: PPN32" "$Q/target/sh4/helper.c" || { sedi 's/(mem_value \& 0x1ffffc00) >> 10/(mem_value \& 0xfffffc00) >> 10; \/* cic: PPN32 *\//' "$Q/target/sh4/helper.c"; sedi 's/#define PTEL_PPN_BITS (19)/#define PTEL_PPN_BITS (22)/' "$Q/target/sh4/cpu.h"; }
# interrupções IRL (INTEVT 0x200..0x3e0) têm nível fixo codificado no vetor: nível = (0xf0 - (vetor-0x200)/2) >> 4;
# o sh_intc ignora prioridade (FIXME deles), o que gera tempestade quando o ISR roda com IMASK == nível
grep -q "cic: IRL" "$Q/hw/intc/sh_intc.c" || "$PY" - "$Q/hw/intc/sh_intc.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace("        if (source->pending) {\n            trace_sh_intc_pending(desc->pending, source->vect);",
"        if (source->pending) {\n            /* cic: IRL */\n            if (source->vect >= 0x200 && source->vect <= 0x3e0 &&\n                ((0xf0 - ((source->vect - 0x200) >> 1)) >> 4) <= imask) {\n                continue;\n            }\n            trace_sh_intc_pending(desc->pending, source->vect);")
s = s.replace("    g_assert_not_reached();\n}\n\ntypedef enum", "    return -1;\n}\n\ntypedef enum",1)
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# flash S29GL: o devf-generic usa o conjunto de comandos de proteção de setor (PPB, entrada AA 55 C0, saída 90 00) para checar/liberar setores;
# o QEMU não o conhece, e o FFS3 monta a partição como somente leitura. Aqui todos os setores ficam sempre desprotegidos.
grep -q "cic: PPB" "$Q/hw/block/pflash_cfi02.c" || "$PY" - "$Q/hw/block/pflash_cfi02.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
s = s.replace("    uint8_t cmd;\n", "    uint8_t cmd;\n    uint8_t ppb_exit;   /* cic: PPB */\n", 1)
s = s.replace("    switch (pfl->cmd) {\n    default:\n        /* This should never happen",
              "    switch (pfl->cmd) {\n    case 0xC0: /* cic: PPB: setores sempre desprotegidos */\n        ret = 1;\n        break;\n    default:\n        /* This should never happen", 1)
s = s.replace("    cmd = value;\n    if (pfl->cmd != 0xA0) {",
              "    cmd = value;\n    if (pfl->cmd == 0xC0) { /* cic: PPB (saída: 90 e 00) */\n        if (cmd == 0x00 && pfl->ppb_exit) { pfl->ppb_exit = 0; goto reset_flash; }\n        pfl->ppb_exit = (cmd == 0x90);\n        return;\n    }\n    if (pfl->cmd != 0xA0) {", 1)
s = s.replace("        case 0x80: /* Erase */\n        case 0x90: /* Autoselect */\n        case 0xA0: /* Program */\n            pfl->cmd = cmd;\n            trace_pflash_write_start(pfl->name, cmd);\n            break;",
              "        case 0xC0: /* cic: PPB */\n            pfl->cmd = 0xC0; pfl->wcycle = 0; pfl->ppb_exit = 0;\n            return;\n        case 0x80: /* Erase */\n        case 0x90: /* Autoselect */\n        case 0xA0: /* Program */\n            pfl->cmd = cmd;\n            trace_pflash_write_start(pfl->name, cmd);\n            break;", 1)
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# fast TLB (docs/CIC.md): replacing a UTLB/ITLB entry no longer flushes QEMU's own TLB, and common misses are refilled without an exception.
# CIC_TLB=0 at run time = original behavior
grep -q "cic: fast TLB" "$Q/target/sh4/helper.c" || "$PY" - "$Q/target/sh4/helper.c" <<'EOP'
import re, sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
if 'void cpu_load_tlb(' not in s:
    sys.exit('fast TLB: no SH-4 TLB code in ' + p if s.count('\n') > 100 else 0)          # short file = the stub tree of tests/test_win_cic.py
def sub(old, new, n=1):
    global s
    assert s.count(old) >= 1, 'pattern not found: ' + old[:60]
    s = s.replace(old, new, n) if n else s.replace(old, new)

# every page flush of this file: only the two MMU modes SH-4 has (QEMU flushes all 22 otherwise)
s = re.sub(r'tlb_flush_page\(', 'cic_flush_page(', s)
sub("/* Find the corresponding entry in the right TLB", '''/*
 * cic: fast TLB. Replacing a UTLB/ITLB entry does not drop the translation from QEMU's own TLB: the guest then behaves like a CPU with a
 * larger TLB, which software can only notice by getting fewer misses. What must still work is invalidation. QNX always reads the TLB arrays by
 * index first (or uses MMUCR.TI, or changes the ASID, which already flush everything), so the first access to an array after a replacement
 * drops everything QEMU kept. CIC_TLB=0 restores the original behavior.
 */
#define CIC_MMU_MODES 3          /* 0 = privileged, 1 = user */
static bool cic_tlb_stale;       /* QEMU may hold translations that are no longer in the UTLB/ITLB */
static uint32_t cic_miss_page = 1;      /* page of the last TLB miss exception (1 = none) */

static bool cic_fast_tlb(void)
{
    static int on = -1;
    if (unlikely(on < 0)) {
        const char *e = getenv("CIC_TLB");
        on = !e || atoi(e) != 0;
    }
    return on;
}

static void cic_flush_page(CPUState *cs, vaddr addr)
{
    if (cic_fast_tlb()) {
        tlb_flush_page_by_mmuidx(cs, addr, CIC_MMU_MODES);
    } else {
        tlb_flush_page(cs, addr);
    }
}

/* a valid entry is being replaced by another page */
static void cic_evict_page(CPUState *cs, vaddr addr)
{
    if (cic_fast_tlb()) {
        cic_tlb_stale = true;
    } else {
        cic_flush_page(cs, addr);
    }
}

/* the guest looks at or edits the TLB arrays */
static void cic_tlb_sync(CPUSH4State *env)
{
    if (cic_tlb_stale) {
        cic_tlb_stale = false;
        tlb_flush(env_cpu(env));
    }
}

/* Find the corresponding entry in the right TLB''')
sub("    if (ientry->v) {\n        cic_flush_page(", "    if (ientry->v) {\n        cic_evict_page(")
sub('''        vaddr address = entry->vpn << 10;
        cic_flush_page(cs, address);
    }

    /* Take values''', '''        vaddr address = entry->vpn << 10;
        cic_evict_page(cs, address);
    }
    if (cic_fast_tlb()) {
        /* loaded without a miss on that page: QEMU may still hold its previous translation */
        uint32_t page = (cpu_pteh_vpn(env->pteh) << 10) & TARGET_PAGE_MASK;
        if (page != cic_miss_page) {
            cic_flush_page(cs, page);
        }
        cic_miss_page = 1;
    }

    /* Take values''')
sub("    tlb_flush(env_cpu(s));\n}", "    cic_tlb_stale = false;\n    tlb_flush(env_cpu(s));\n}")
for f in ('uint32_t cpu_sh4_read_mmaped_itlb_addr', 'uint32_t cpu_sh4_read_mmaped_itlb_data', 'uint32_t cpu_sh4_read_mmaped_utlb_addr', 'uint32_t cpu_sh4_read_mmaped_utlb_data',
          'void cpu_sh4_write_mmaped_itlb_addr', 'void cpu_sh4_write_mmaped_itlb_data', 'void cpu_sh4_write_mmaped_utlb_addr', 'void cpu_sh4_write_mmaped_utlb_data'):
    i = s.index(f); j = s.index('\n{\n', i) + 3
    # declarations first: the call goes before the first blank line after the opening brace
    k = s.index('\n\n', j)
    s = s[:k] + '\n\n    cic_tlb_sync(s);' + s[k:]
sub('''    case MMU_ITLB_MISS:
    case MMU_DTLB_MISS_READ:
        cs->exception_index = 0x040;''', '''    case MMU_ITLB_MISS:
    case MMU_DTLB_MISS_READ:
        cic_miss_page = address & TARGET_PAGE_MASK;
        cs->exception_index = 0x040;''')
sub('''    case MMU_DTLB_MISS_WRITE:
        cs->exception_index = 0x060;''', '''    case MMU_DTLB_MISS_WRITE:
        cic_miss_page = address & TARGET_PAGE_MASK;
        cs->exception_index = 0x060;''')
sub("bool superh_cpu_tlb_fill(CPUState *cs,", '''/*
 * cic: TLB refill without an exception. The miss handler of this QNX kernel only copies an entry of a two-level page table to the UTLB. The
 * same is done here, with the same effect on PTEH, PTEL, TEA and MMUCR.URC. It is used only if the code at VBR + 0x400 is exactly that handler;
 * an empty or invalid entry still raises the exception, and the kernel takes its slow path.
 */
#define CIC_MISS_WORDS 37         /* instructions; five constants follow at +0x64, +0x68, +0x6c, +0x74 and +0x78 */
#define CIC_MISS_SHA256 "60469ee71fd7aa62c25d0d467889521c19cd818d4b3a227c0d6fec6cb9fdcacd"

static bool cic_known_miss_handler(CPUSH4State *env)
{
    static uint32_t checked_vbr;
    static int good, tries;
    uint32_t a = (env->vbr + 0x400) & 0x1fffffff;
    if (env->vbr == checked_vbr && (good || tries > 1000)) {
        return good;
    }
    if (env->vbr != checked_vbr) {
        tries = 0;
    }
    checked_vbr = env->vbr;
    tries++;                    /* the kernel copies its handlers after setting VBR */
    good = 0;
    if ((env->vbr >> 30) != 2) {
        return false;
    }
    static const uint8_t lit[] = { 0x64, 0x68, 0x6c, 0x74, 0x78 };
    uint8_t buf[CIC_MISS_WORDS * 2 + sizeof(lit) * 4];
    address_space_read(&address_space_memory, a, MEMTXATTRS_UNSPECIFIED, buf, CIC_MISS_WORDS * 2);
    for (int i = 0; i < ARRAY_SIZE(lit); i++) {
        address_space_read(&address_space_memory, a + lit[i], MEMTXATTRS_UNSPECIFIED, buf + CIC_MISS_WORDS * 2 + i * 4, 4);
    }
    g_autofree char *sum = g_compute_checksum_for_data(G_CHECKSUM_SHA256, buf, sizeof(buf));
    good = strcmp(sum, CIC_MISS_SHA256) == 0;
    return good;
}

static bool cic_walk(CPUSH4State *env, uint32_t address)
{
    uint32_t l1, pte;
    if (!cic_fast_tlb() || (env->ttb >> 30) != 2 || !cic_known_miss_handler(env)) {
        return false;
    }
    l1 = address_space_ldl_le(&address_space_memory, (env->ttb + (address >> 22) * 4) & 0x1fffffff, MEMTXATTRS_UNSPECIFIED, NULL);
    if ((l1 >> 30) != 2) {
        return false;
    }
    pte = address_space_ldl_le(&address_space_memory, (l1 + ((address & 0x3ff000) >> 10)) & 0x1fffffff, MEMTXATTRS_UNSPECIFIED, NULL);
    if (!(pte & 0x100)) {
        return false;
    }
    env->pteh = (env->pteh & PTEH_ASID_MASK) | (address & PTEH_VPN_MASK);
    env->tea = address;
    if (env->pteh >= 0xd0000000) {
        env->mmucr &= 0xffff03ff;
    }
    env->ptel = pte;
    cic_miss_page = address & TARGET_PAGE_MASK;
    cpu_load_tlb(env);
    return true;
}

bool superh_cpu_tlb_fill(CPUState *cs,''')
sub("    ret = get_physical_address(env, &physical, &prot, address, access_type);\n\n    if (ret == MMU_OK) {", '''    ret = get_physical_address(env, &physical, &prot, address, access_type);
    if ((ret == MMU_DTLB_MISS_READ || ret == MMU_DTLB_MISS_WRITE || ret == MMU_ITLB_MISS) && cic_walk(env, address)) {
        ret = get_physical_address(env, &physical, &prot, address, access_type);
    }

    if (ret == MMU_OK) {''')
if '#include "system/address-spaces.h"' not in s:
    sub('#include "cpu.h"\n', '#include "cpu.h"\n#include "system/address-spaces.h"\n#include "system/memory.h"\n')
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
# timer ticks: acknowledging one no longer restarts the counter, and late ones are not lost (the QNX clock ran at about 2/3 of real time)
if [ -f "$Q/hw/timer/sh_timer.c" ] && ! grep -q "cic: timer ticks" "$Q/hw/timer/sh_timer.c"; then "$PY" - "$Q/hw/timer/sh_timer.c" <<'EOP'
import sys
p = sys.argv[1]; s = open(p, encoding='utf-8', newline='').read()
def sub(old, new):
    global s
    assert s.count(old) == 1, 'pattern not found: ' + old[:60]
    s = s.replace(old, new)
sub("    int enabled;\n    qemu_irq irq;\n} SHTimerState;", '''    int enabled;
    int missed;         /* cic: ticks that came while the previous one was not acknowledged yet */
    qemu_irq irq;
} SHTimerState;

/*
 * cic: timer ticks. Acknowledging an interrupt (writing TCR with UNF = 0) used to stop and restart the counter, and a tick that came before the
 * previous one was acknowledged was lost. The QNX clock counts these ticks, so it ran at about 2/3 of real time. Now the counter keeps running
 * and late ticks are delivered one after the other. The limit covers a host that was suspended.
 */
#define CIC_MAX_MISSED 250''')
sub("    case OFFSET_TCR:\n        ptimer_transaction_begin(s->timer);\n", '''    case OFFSET_TCR:
        if (s->enabled && ((value ^ s->tcr) & (TIMER_TCR_TPSC | TIMER_TCR_CKEG)) == 0) {
            /* same clock: only flags and the interrupt enable change */
            if ((value & TIMER_TCR_UNF) == 0) {
                s->int_level = 0;
            }
            s->tcr = value & ~(TIMER_TCR_UNF | TIMER_TCR_ICPF);
            sh_timer_update(s);
            if (!s->int_level && s->missed > 0) {
                s->missed--;
                s->int_level = 1;
                sh_timer_update(s);
            }
            return;
        }
        s->missed = 0;
        ptimer_transaction_begin(s->timer);
''')
sub("    SHTimerState *s = opaque;\n    s->int_level = s->enabled;\n", '''    SHTimerState *s = opaque;
    if (s->enabled && s->int_level && (s->tcr & TIMER_TCR_UNIE) && s->missed < CIC_MAX_MISSED) {
        s->missed++;
    }
    s->int_level = s->enabled;
''')
open(p, 'w', encoding='utf-8', newline='').write(s)
EOP
fi
# CIC_PATCH_ONLY=1: só aplica os patches na árvore (o build-sh4-windows.sh precisa deles antes do configure)
[ -n "${CIC_PATCH_ONLY:-}" ] && exit 0
cd "$B" && ninja qemu-system-sh4$EXE
mkdir -p "$H/../../bin"
cp "$B/qemu-system-sh4$EXE" "$H/../../bin/qemu-system-sh4$EXE" 2>/dev/null || true
