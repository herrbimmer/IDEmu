# Entry Evo / EntryNav2 — estado em 2026-12-09

A Entry Evo (EntryNav2, "Alpine EntryEvo Sample Distro 1.5.1") é a head unit de entrada da BMW e da MINI de 2018 a 2021: TI Jacinto 6
(Cortex-A15 + PowerVR SGX544), Linux 3.12, Ubuntu EGLIBC 2.15 (ARMv7 hard-float), systemd 206, e um IPU (o outro núcleo do Jacinto) que fala
MOST com o carro e chega ao Linux por "vMOST". O IDEmu a roda como a geração **`entryevo`**: mesmo HMI da família ID5
(`EntryEvo_ID5_2111_Release ID5_2111-540-2142A`), mesma tabela de codificação da NBT Evo, desenho pela mesma ponte GL (glhost).

**Resultado (MINI, 002_162_001):** o ambiente é criado e compilado pelo IDEmu, sobe em ~20 s até o HMI, a codificação do ambiente chega ao
HMI, e o **menu principal da MINI aparece na tela do IDEmu cerca de 60 s depois da partida** (1280 × 480, sem aceleração: QEMU TCG). O HMI
fica no menu, estável (log `visible updates = 0fps`: nada anima, então não há quadros novos). Com o IPU virtual respondendo ao vMOST
(abaixo), **o toque, o rotor, o aperto e as teclas do controlador navegam no HMI**: tocar em "My MINI" abre a lista, BACK fecha a tela,
o rotor muda o foco do menu principal (Media muda o tema para laranja) e o aperto abre a entrada com foco.

**BMW (pacote 3bbd, F48 com `hmi_version` `id6_light`):** o mesmo caminho vale sem mudança: o menu de blocos do iDrive 6 aparece, o
rotor anda pelos blocos, o toque no bloco Communication abre o menu dele, BACK e aperto funcionam. A marca BMW i (3bc1) não foi testada.

## Como usar

```bash
python3 -m idemu create '{"kind": "entryevo", "brand": "mini", "name": "EntryEvo MINI F54"}'
python3 -m idemu build entryevo-mini-f54
python3 -m idemu run entryevo-mini-f54
```

Ou pela interface: geração **Entry Evo** no assistente (os pacotes vêm da PSdZData configurada, ou escolhidos na etapa de arquivos).
`brand`: `mini` (padrão, pacote 3bbe), `bmw` (3bbd) ou `bmwi` (3bc1). A codificação do ambiente usa os campos do iDrive 5/6 (`coding`:
`display`, `hmi_version`, `navi`, `extra`...); padrões: MINI F54 (8,8" 1280 × 480, `id5_plus_plus`, Rueko) e BMW F48 (8,8", `id6_light`).

Precisa de:
* os pacotes SWE **002_162_001**: `swfl_00003bb8` (sistema), `3bbf` (HMI), `3bc0` (dados comuns), `3bc2` (carros) e o da marca;
* o kernel **Debian bookworm `linux-image-6.1.0-50-armmp_6.1.176-1_armhf.deb`** (sha256 `ddd1d8dd…e982a`) em `entryevo/kernel/` (ou
  `IDEMU_ENTRYEVO_KERNEL=<.deb>`). Nada dele vai ao repositório; outro `linux-image-*-armmp` com os mesmos módulos também serve;
* `qemu-system-arm` (Homebrew) e o `bin/glhost` (`src/glhost/build.sh`).

A imagem (`entryevo/root-<marca>.img`, ext2 de 2 GB, `vmlinuz`, `initrd.img`) é compartilhada pelos ambientes da mesma marca, como no
iDrive 7. A compilação leva ~1 minuto.

## Como funciona

* **Imagem** (`idemu/entryevo.py` `build`): `idemu/apn.py` extrai o arquivo APN de cada pacote (`python3 -I`, só leitura: registro de
  montagem tipo 0x21, tamanho do destino de links em +6, pontos de montagem trocados pelo arquivo/link de mesmo nome), os ajustes do
  emulador são aplicados (abaixo) e `tools/mgu/mkext2.py` grava a ext2. O initramfs é montado aqui: o `busybox` e a libc da própria head unit,
  os módulos virtio/ext4/bridge/8021q/dummy do .deb e o roteiro `idemu/guest_entryevo/init`.
* **Máquina**: QEMU `virt`, `cortex-a15`, 2 núcleos, 1 GB, raiz em virtio-blk (`snapshot=on`: nada é gravado na imagem), rede de usuário,
  console serial ligado ao IDEmu (shell de root no lugar do login: SSH e aba de logs), duas portas virtio-serial: `idemu.gl` (ponte GL) e
  `idemu.input` (entrada).
* **Cada partida** ganha um segundo arquivo no initramfs (`run_overlay`): os 17 blocos de codificação, `CSM4/OperationMode`, `/etc/idemu/env`
  e os arquivos do IDEmu para o guest (`idemu/guest_entryevo`: roteiros, unidades, bibliotecas). O `init` os copia para a raiz antes do
  systemd; mudar um deles não exige recompilar a imagem.
* **Ajustes nas unidades do firmware** (`apply_overlay`): `ipcvmost` → `imcrelay`; `vmostd` com `ExecStartPost=-` (o bootwart-daemon não
  existe); `net-init` → `idemu-netinit.sh`; `HmiMain3D` → `idemu-hmi.sh`; `serial-getty@ttyAMA0` mascarado. Unidades novas: `idemu-net`,
  `idemu-wl`, `idemu-dlt`, `idemu-shell`, `idemu-diag`.

### IPU e vMOST

O `ipcvmost` mapeia os registradores do IPU por `/dev/mem` (no QEMU: "external abort on non-linefetch"). O `imcrelay`
(`src/entryevo/imcrelay.c`, estático, chamadas de sistema diretas) serve os dois sockets IMC do `vmostd` (`/var/run/IMC_Vmost_socket` e
`..._high`) e os liga por TCP a 10.0.2.100:5701/5702, que o QEMU encaminha (guestfwd) ao **IPU virtual** do IDEmu (`idemu/vmost.py`), que
registra tudo em `logs/ipu.log` e responde como o "FADO" do `libvmostpluginimc`.

Quadro IMC (os dois sentidos): `u32le 0x5D1D42B6`, `u32be 0x67<<24 | tamanho`, `u32be tipo`, dados. Do vmostd para o IPU: 2 mensagem MOST,
4 registro de FBlock local, 5/6 desregistro, 7 sombra (proxy). Do IPU para o vmostd (`ImcConnection::handleIncomingMessage`): 0 endereço do
nó (u16 BE), 1 estado, 2 mensagem MOST de controle, 3 MOST High, 9 estado da configuração da rede (u8, 1 = OK), 10 ping, 12 registro
central (u16 FBlocks, u16 sombras, entradas de 3 bytes; só a contabilidade do plugin), 13 memória MOST High, 14 "mande o registro de
sombras". Mensagem MOST: os dados e um rodapé de 8 bytes: endereço (u16 BE; destino na ida, origem na volta), FBlock, instância, função
(u16 BE), tipo de operação, 0.

O que o IPU virtual faz, na ordem em que o HMI precisou:

1. **Rede no ar**: no primeiro quadro do vmostd manda o endereço do nó (0x0100) e a configuração OK (tipo 9 = 1): o HMI loga
   `VMOSTConfigurationStatus VMOSTOk` (antes, `VMOSTNOK` / `SVC_BusNotOk`).
2. **Registro central**: responde `Get NetworkMaster.CentralRegistry` (02.00, função 0xA01) com os FBlocks do carro (nó 0x0101): os de
   `VmostIpu.CAR` e toda sombra que o guest registrou (tipo 7), menos as de fornecedor (0xF0+). Sem isso os proxies do HMI não assinam nada.
3. **Propriedades do carro**: `Notification.Set` (função 0x001: `[1][ouvinte u16][funções u16...]`) e `Get` respondidos pelo `MostCar`
   do iDrive 5/6 (`idemu/most.py`: mesmo HMI ID5, mesmos FBlocks e layouts): energia `PM_fullon_useron` (d1.02 0x430/0x434), chave no
   carro (0xC10), terminal (05.00 0x21F)... Com isso `ePowerMode=3, bKeyInCar=1 => bMenuEnabled=1` (antes os menus ficavam desligados).
   Sem valor conhecido, o ack da assinatura vai só de vez em quando (o HMI a repete até ter um Status).
4. **Tela ligada** (propriedades que o próprio IPU mantém, `VmostIpu.props`, que valem também dentro do `MostCar`):
   `SystemFunctionPowerMode.UserMonitorControl` (d1.02 0x432) = 1 e aceita o `Set` do HMI; `Monitor.MonitorStatusFront` (6f.01 0x100,
   layout de `CPxyMonitor::CMonitorStatusFront::onIncomingMessage`: Pos u16, StatusDisplay, PositionMonitor, Screenformat, TypeMonitor,
   Resolution, **StatusPicture = 2**, ColorResolution, StatusMonitorReady, SyncError). Sem elas o `CHmiDisplayService` fica em
   `m_bDisplayEnabled=0` / `m_bMonitorHardwareOn=0` e usa cada toque só para pedir `UserMonitorControl.set(1)` (tela preta ou parada).
5. **Controlador iDrive** (abaixo).

### Codificação

O `libhmicoding` da Entry Evo é gerado do mesmo CAFD do HMI da NBT Evo (`HU_NBT_EVO_00001ef6_006_055_001`): as 3827 entradas da sua tabela
`CODING_FEATURE` são as do dicionário do IDEmu (`idemu/data/coding_dict.json.z`), então o `codegen` vale sem mudança. O HMI lê cada bloco
com `pclKeyReadData(0, "coding/<BLOCO>")`: HMI 0x3000, EXBOX, AUDIO_TUNER_TRAFFIC, TELEFON_TELEMATIK_ONLINE, SYSTEM_EINSTELLUNGEN,
DISPLAY_PIP_CONFIG, NAVIGATION, LANGUAGE, FES, EFFICIENT_DYNAMICS, SARAH, TOUCH_COMMAND, HUD, KOMBI (0x300d), TL_ID, CAF_ID, SIGNATURE, e
`CSM4/OperationMode` (1 byte). A base é o conjunto padrão do próprio firmware (`/opt/hmi/data/ro/Rueko/`; também há `BIS` e `RSE_HIGH`,
campo `coding.coding_set`), com o perfil do ambiente por cima (`entryevo.coding_blocks`). O `libpclhook.so` (`src/entryevo/pclhook.c`,
LD_PRELOAD) responde essas chaves com os arquivos de `/opt/idemu/pcl/0/` e registra as leituras em `/tmp/pclhook.log`. O log do HMI confirma:
`read CarSharing CSM4 operation mode 0`, `CCodingChangeChecker::hasCodingFilesChanged(): 1`.

### O que o HMI esperava (em ordem)

1. **Codificação** na persistência: sem ela o HMI fica em `ASSERTION FAILED ... pclKeyReadData failed for CSM4/OperationMode` (resolvido acima).
2. **Compositor Wayland**: o `winston.service` do firmware é um "dummy" que só espera `/tmp/winston.pid` e `wayland-0`. O `idemu-wl`
   (`src/entryevo/wlstub.c`, porte do `src/mgu/wlstub.c` do iDrive 7) cria os dois e responde ao protocolo: `wl_compositor`, `wl_output`,
   `wl_seat`, `wl_shell` (o HMI da Entry Evo o usa), `ivi_application`, `ivi_controller`. Dois detalhes do ilmControl 1.2.0: o evento
   `ivi_controller.screen` tem de trazer o id do **wl_output do próprio cliente** (senão "Failed to allocate memory for screen_context") e
   `ivi_controller.surface(id)` tem de ir a **todas** as conexões com ivi_controller (o ilmControl usa outra conexão que a do
   `ivi_application`; sem isso, "failed to get surface context 0x0").
3. **D-Bus de sessão**: o firmware só põe `DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/session_bus_socket` no ambiente dos shells
   (`/etc/profile.d/dbus-session.sh`); sem ele o HMI parava 75 s em `CSvcCommonAPINode::init: load runtime DBus` e o watchdog do systemd
   o matava. O `idemu-hmi.sh` o define.
4. **SOME/IP-SD**: a pilha SOME/IP do HMI (`StackApplication.cpp:269`) espera `/tmp/sd_standby` do `sd-daemon`, que exige a rede interna do
   carro (ponte `vbr0` com as VLANs 73/77/80, `vbr0.73` = 160.48.199.119/25). O `net-init.sh` do firmware a monta sobre o Ethernet real e o
   ICEC; o `idemu-netinit.sh` monta a mesma ponte com uma porta `dummy` (portadora no ar). Com isso o HMI segue até `mainProcess.run()`,
   carrega os widgets (`/opt/hmi/data/ro/mini/id5/widget`...) e desenha o menu.

### Tela (ponte GL)

O HmiMain3D usa só o GLES2 que o codificador da NBT Evo já cobre (`src/shim/gles.c`), 11 funções EGL e `wl_egl_window_create/destroy`.
`src/entryevo/build.sh` gera `libGLESv2.so.2` (gles.c + `bridge.c` + `egl.c`) e `libEGL.so.1` / `libpvr_wlegl.so` (só a exigem); o
`idemu-hmi.sh` as põe em LD_PRELOAD (os sonames ficam resolvidos por elas, antes das do PowerVR). O `bridge.c` manda o mesmo fluxo de
operações (`glops.h`) pela porta virtio-serial `idemu.gl`, que o QEMU liga ao socket do glhost: pedido `[u32 tamanho][ops]`, resposta
`[u32 tamanho][dados]`; o glhost responde a todo pedido, então cada envio espera a resposta. Os shaders são binários SGX como os da NBT Evo
(o glhost os reconstrói pela tabela de símbolos, `shgen.c`). O `eglSwapBuffers` manda `OP_SWAP` com o tamanho da janela; o glhost grava o
quadro em `frame.rgb`, que a interface mostra.

Detalhe do ABI: no armhf os argumentos `float` vão em registradores VFP. O `src/shim/gen.py` agora gera os stubs com `GLF`/`FB()` (float no
hard-float, u32 no soft-float da NBT Evo, sem mudança lá).

### Logs

* `logs/console.log`: console serial (systemd, marcos `IDEMU-HMI start`, `idemu-netinit`, o estado do `idemu-diag` a 45 s e 120 s).
* `logs/dlt.log`: o **log DLT** de todos os processos (HMI, vMOST, SomeIP...). O `dlt.service` do firmware só sobe quando o diagnóstico
  ativa o log (`dlt.path`) e aponta para um `/etc/dlt_variant.conf` que não existe; o `idemu-dlt` sobe o `dlt-daemon` do firmware com a
  configuração do IDEmu (nível dos contextos = `IDEMU_ENTRYEVO_DLT`, padrão 4 = info) e o IDEmu lê a porta 3490 do guest (encaminhada pelo
  QEMU) com `idemu/dlt.py`. Com `IDEMU_DLT_GUEST=1` o texto também fica em `/var/log/idemu-dlt.txt` no guest.
* `logs/ipu.log` (quadros IMC do vMOST), `logs/renderer.log` (glhost), `logs/qemu.log`; no guest, `/var/log/idemu-hmi.log` e
  `/var/log/idemu-wl.log`.

### Toque (2026-12-09, parte 2)

O HMI da Entry Evo não importa `wl_seat` (o caminho do iDrive 7, `wl_pointer`, não existe nesta versão). No carro o toque da tela chega
pela rede: o `CTouchDataClient` escuta **UDP 0.0.0.0:30567** e lê PDUs SOME/IP (`processSocketStream` → `readAutosarData` →
`readTouchScreenPduData` → `decodeTouchScreenPduData`):

* cabeçalho de 16 bytes, big-endian (`readUInt32` do `libhmibase` monta os bytes em ordem de rede): id da mensagem, tamanho (8 + carga),
  id do pedido, versão do protocolo, da interface, tipo, código de retorno;
* tela de toque = mensagem **0xB0048002**, carga de **96 bytes** (`sm_iTouchScreenDataSize`; outros: touchpad 12, freespace 8/9/3, ids
  0xB5098001.., 0xB50A8003, 0xB5308001..5);
* a carga é lida em palavras de 32 bits: a 4ª com o byte 1 em 0 e a 6ª com o byte 3 em 0 (senão é outro caso); a 10ª traz o número de dedos
  (bits 16..20) e o X do 1º dedo (bits 0..15); a 12ª o Y (16..31), Z (8..15), tipo (6..7), estado (4..5: 1 toca, 2 move, 3 solta) e o id
  (0..3). O `CTouchData` sai com origem 1 (tela do CID) e o byte "send" (+0x10) em 0, o mesmo que a NBT Evo exige (`docs/TOQUE.md`).

O caminho no IDEmu: clique na interface → `EntryEvoRuntime.touch` → porta virtio-serial `idemu.input` (`d X Y` / `m X Y` / `u`) →
`idemu-wl` (`touch_pdu` em `src/entryevo/wlstub.c`) → UDP 127.0.0.1:30567. Coordenadas em pixels da tela (1280 × 480).

O cliente só aceita a origem 1 com a tela de toque codificada. O perfil do iDrive 5/6 zera `CID_TOUCH` (lá o shim entrega o toque direto);
na Entry Evo `CID_TOUCH`, `CID_HMI_TOUCH` e `CID_HMI_ACTIVATION_VIA_TOUCH` ficam em 1 (`entryevo.ENTRY_TOUCH`; `coding.touch: false` ou
`coding.extra` mudam). Com isso o log do HMI mostra `TCID:true`, `enableTouchDevice(screen, true)` e cada evento:
`Touch data: src=1, fingers=1 ... eventId=1, X=372, Y=266`, e o evento passa por `isTouchDeviceEnabled` até os ouvintes.

O toque só muda a tela depois dos passos 3 e 4 do IPU virtual (menus ligados e tela ligada). O primeiro toque (ou tecla) depois do boot
ainda "acorda" a tela, como no carro.

### Controlador (rotor, aperto, inclinação, teclas)

O controlador é o FBlock MOST **CentralControlSystem** (0xE5), instância 1 (ZGW_01); o IPU virtual o serve (`vmost.Zbe`), com o mesmo
protocolo do `VirtualZBE` do CIC (`idemu/cic.py`) e os layouts do HMI ID5 (`CPxyCentralControlSystem::Cccs*::onIncomingMessage`). Cada
mensagem começa por dois Eccs, remetente e destinatário: `01` = o controlador (o "drivingZbe"), `1D` = a head unit.

* **RotaryEncoder** (0xC10): `01 1D seq pos_hi pos_lo 1E 00`, posição absoluta (o HMI anda pela diferença). Com o campo de estouro do
  layout completo (8 bytes) o HMI acusa `SVC_NumberOutOfRange E5.01.C10 | Offset 7`: nesta versão ele não vem.
* **RotaryEncoderConfig** (0xC30): o `Set` do HMI é `1D 01 handle opções detentes(u16) início(u16) sensor` (`1D 01 nn 00 0000 7FFF 1E`);
  o controlador confirma com `01 1D handle 00` e passa a contar a partir do **início** (32767). Abaixo dele o HMI só reconfigura (log
  `[CCS] (ePU, h, #d, s, o)=(1, 0x1, 0, 32767, 0)`) e o rotor não anda.
* **PushButton** (0xC20): `01 1D seq estado dir campo bits`: campo 0x1E + bits 1 = aperto; 0x1D + dir 1/2/4/8 = inclinação; campo 0 +
  bits = teclas (1 MENU, 2 BACK, 4 OPTION, 8 RADIO, 16 MEDIA, 32 NAV, 64 TEL).
* **Vivo**: o HMI só usa um controlador "vivo": `CccsState` do CCSVirtualFBlock (e5.0F, do gateway) = `01 1D cnt 06` (remetente =
  drivingZbe, estado 6; `CHmiCCSController::onCCSState`). Sem isso: `[CCS] Cannot set configuration: (pu, active, alive)=(1, 1, 0)`.

No log do HMI: `[CCS] Sending CHmiControllerEvent: (KeyCode, pressed, longpressed)=(2, 1, 0)`, `controllerEvent: KeyCode=13` (giro) e
`GraphicalContext: ... FocusIndex=...` mudando a cada passo. O `rotor`/`key` do runtime (interface, API `input/rotor` e `input/key`) vão
direto ao `Zbe`; os códigos de tecla são os da interface (os do CIC).

Ferramenta usada para achar isto: os escopos OTF do HMI (`OTF_trace`, no libhmibase) são contextos DLT cujo id é o CRC-16/CCITT (início
0xFFFF) do nome do escopo (`HmiInput_CTouchDataClient` = `7e67`, `HmiMain_CHmiCCSController_onCCSRotaryEncoder` = `4db2`), registrados
num nível baixo. Um `SetLogLevel` do DLT (serviço 0x01, apid `HMI`, ctid do escopo) pela porta 3490 os liga em tempo de execução.

## O que falta

* **Boot intermitente**: em parte dos boots (2 de 6 nas últimas medidas; também visto antes do IPU virtual) a thread principal do HMI
  para na inicialização dos aplicativos (`alive check TimeOut on proc unit 100`) e o menu não aparece; parar e iniciar de novo resolve.
* IPU virtual: idioma, dados do carro além dos do `MostCar`, controladores "35up" (e5.03/e5.05), telefone e navegação.
* Qualidade da imagem: sem o GLSL decompilado dos shaders (`bin/glsl`), alguns efeitos saem diferentes do carro. O mais visível é o
  realce do item com foco: uma faixa laranja (MINI) ou branca (BMW) cobre o texto dele.
* Boot rápido (snapshot), editor de codificação, Windows nativo, a marca BMW i.
