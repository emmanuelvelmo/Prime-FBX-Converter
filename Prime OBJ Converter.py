import os  # Operaciones del sistema de archivos
import pathlib  # Manejo moderno de rutas de archivos y directorios
import struct  # Interpretación de datos binarios (big-endian, little-endian)

# VARIABLES GLOBALES DE ESTADO DEL SCRIPT
search_folder = None  # Directorio origen donde buscar archivos CMDL, MREA y TXTR
indice_archivos_busqueda = {}  # Diccionario recursivo {nombre_archivo_minuscula: Path}
models_folder = None  # Directorio destino donde guardar carpetas con OBJ y MTL
textures_folder_name = "TXTR"  # Nombre de subcarpeta (o ruta) destino para las texturas BMP
nombre_escena_actual = None  # Nombre del grupo actual indicado por 'Name:'

# VARIABLES GLOBALES DE ACUMULACIÓN DE ESCENA
escena_vertices = []  # Lista global de coordenadas 3D (x, y, z) de la escena actual
escena_uvs = []  # Lista global de coordenadas UV (u, v) de la escena actual
escena_normales = []  # Lista global de vectores normales (nx, ny, nz) de la escena actual
escena_grupos = []  # Lista de bloques geométricos (nombre_grupo, dict_caras_por_mat)
escena_materiales = []  # Lista de tuplas (nombre_mat, ruta_textura_mtl) de la escena
escena_archivos_fallidos = []  # Lista de nombres de archivos que fallaron en la escena actual


# FUNCIONES DE TEXTURAS (TXTR -> BMP)
# Genera el encabezado estándar BMP de 54 bytes en formato little-endian
def crear_header_bmp(ancho_val, alto_val):
    tamano_datos = ancho_val * alto_val * 3  # Bytes totales de píxeles RGB
    tamano_archivo = 54 + tamano_datos  # Tamaño completo del archivo BMP
    header_bmp = bytearray(54)  # Arreglo vacío para la cabecera

    header_bmp[0] = 0x42  # Firma 'B'
    header_bmp[1] = 0x4D  # Firma 'M'
    struct.pack_into("<I", header_bmp, 2, tamano_archivo)  # Tamaño total del archivo
    struct.pack_into("<I", header_bmp, 10, 54)  # Desplazamiento de inicio de píxeles
    struct.pack_into("<I", header_bmp, 14, 40)  # Tamaño de cabecera DIB
    struct.pack_into("<i", header_bmp, 18, ancho_val)  # Ancho de la imagen
    struct.pack_into("<i", header_bmp, 22, alto_val)  # Alto de la imagen
    struct.pack_into("<H", header_bmp, 26, 1)  # Número de planos de color
    struct.pack_into("<H", header_bmp, 28, 24)  # Profundidad de color (24 bits RGB)
    struct.pack_into("<I", header_bmp, 34, tamano_datos)  # Tamaño del bloque de imagen

    return header_bmp


# Convierte un valor de color RGB565 (16 bits) a tupla RGB888 (24 bits)
def color_565_a_rgb(color_565):
    rojo_val = ((color_565 >> 11) & 0x1F) * 255 // 31  # Extraer 5 bits rojos y escalar
    verde_val = ((color_565 >> 5) & 0x3F) * 255 // 63  # Extraer 6 bits verdes y escalar
    azul_val = (color_565 & 0x1F) * 255 // 31  # Extraer 5 bits azules y escalar

    return (rojo_val, verde_val, azul_val)


# Convierte un valor de color RGB5A3 (16 bits) a tupla RGB888 (24 bits)
def color_5a3_a_rgb(color_5a3):
    # Verificar si el bit superior indica formato sin transparencia (RGB555)
    if color_5a3 & 0x8000:
        rojo_val = ((color_5a3 >> 10) & 0x1F) * 255 // 31  # Extraer 5 bits rojos
        verde_val = ((color_5a3 >> 5) & 0x1F) * 255 // 31  # Extraer 5 bits verdes
        azul_val = (color_5a3 & 0x1F) * 255 // 31  # Extraer 5 bits azules

        return (rojo_val, verde_val, azul_val)
    else:
        rojo_val = ((color_5a3 >> 8) & 0x0F) * 255 // 15  # Extraer 4 bits rojos
        verde_val = ((color_5a3 >> 4) & 0x0F) * 255 // 15  # Extraer 4 bits verdes
        azul_val = (color_5a3 & 0x0F) * 255 // 15  # Extraer 4 bits azules

        return (rojo_val, verde_val, azul_val)


# Decodifica un bloque comprimido CMPR (DXT1) de 8 bytes a 16 píxeles RGB
def decodificar_bloque_cmpr(bloque_datos):
    color_0 = (bloque_datos[0] << 8) | bloque_datos[1]  # Primer color base de 16 bits
    color_1 = (bloque_datos[2] << 8) | bloque_datos[3]  # Segundo color base de 16 bits

    rgb_0 = color_565_a_rgb(color_0)  # Convertir color 0 a RGB
    rgb_1 = color_565_a_rgb(color_1)  # Convertir color 1 a RGB

    # Calcular paleta interpolada de 4 colores según orden de magnitud
    if color_0 > color_1:
        colores_lista = [
            rgb_0,
            rgb_1,
            tuple((2 * rgb_0[i] + rgb_1[i]) // 3 for i in range(3)),
            tuple((rgb_0[i] + 2 * rgb_1[i]) // 3 for i in range(3)),
        ]
    else:
        colores_lista = [
            rgb_0,
            rgb_1,
            tuple((rgb_0[i] + rgb_1[i]) // 2 for i in range(3)),
            (0, 0, 0),
        ]

    indices_lista = []  # Lista de 16 índices de 2 bits

    # Extraer los 4 índices de cada uno de los 4 bytes siguientes
    for byte_val in bloque_datos[4:8]:
        for bit_pos in range(3, -1, -1):
            indices_lista.append((byte_val >> (bit_pos * 2)) & 0x3)

    return [colores_lista[idx] for idx in indices_lista]


# Decodifica un archivo de textura propietario TXTR y lo guarda como imagen BMP
def txtr_a_bmp(ruta_entrada, ruta_salida):
    # Abrir archivo binario TXTR y leer cabecera
    with open(ruta_entrada, "rb") as archivo_txtr:
        header_val = archivo_txtr.read(12)  # Leer 12 bytes de cabecera

        if len(header_val) < 12:
            return False

        formato_tx, ancho_val, alto_val, mipmaps_val = struct.unpack(
            ">IHHI", header_val
        )  # Extraer metadatos
        datos_val = archivo_txtr.read()  # Leer datos de píxeles restantes

    if ancho_val == 0 or alto_val == 0:
        return False

    pixeles_matriz = [
        [[0, 0, 0] for iter_val in range(ancho_val)] for iter_val in range(alto_val)
    ]  # Matriz de imagen
    pos_cursor = 0  # Puntero de lectura en los datos

    # Decodificar según el identificador de formato gráfico GX
    if formato_tx == 0xA:
        # Formato CMPR (macrobloques de 8x8 compuestos por sub-bloques 4x4)
        for y_val in range(0, alto_val // 4, 2):
            for x_val in range(0, ancho_val // 4, 2):
                for dy_val in range(2):
                    for dx_val in range(2):
                        bloque_val = datos_val[
                            pos_cursor : pos_cursor + 8
                        ]  # Extraer bloque de 8 bytes
                        pos_cursor += 8

                        if len(bloque_val) < 8:
                            continue

                        pixeles_bloque = decodificar_bloque_cmpr(
                            bloque_val
                        )  # Obtener 16 píxeles
                        bx = (x_val + dx_val) * 4  # Coordenada X destino
                        by = (y_val + dy_val) * 4  # Coordenada Y destino

                        # Volcar píxeles del bloque 4x4 en la matriz
                        for py in range(4):
                            for px in range(4):
                                if by + py < alto_val and bx + px < ancho_val:
                                    pixeles_matriz[by + py][bx + px] = (
                                        pixeles_bloque[(py * 4) + px]
                                    )
    elif formato_tx == 0x8:
        # Formato RGB5A3 (bloques 4x4 de 16 bits por píxel)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 2 > len(datos_val):
                            break

                        val_pixel = struct.unpack_from(">H", datos_val, pos_cursor)[
                            0
                        ]  # Leer píxel de 2 bytes
                        pos_cursor += 2

                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py][bx + px] = color_5a3_a_rgb(
                                val_pixel
                            )
    elif formato_tx == 0x7:
        # Formato RGB565 (bloques 4x4 de 16 bits por píxel)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 2 > len(datos_val):
                            break

                        val_pixel = struct.unpack_from(">H", datos_val, pos_cursor)[
                            0
                        ]  # Leer píxel de 2 bytes
                        pos_cursor += 2

                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py][bx + px] = color_565_a_rgb(
                                val_pixel
                            )
    elif formato_tx == 0x9:
        # Formato RGBA8 (bloques 4x4 divididos en canales AR y GB)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                if pos_cursor + 64 > len(datos_val):
                    break

                ar_bloque = datos_val[
                    pos_cursor : pos_cursor + 32
                ]  # Primeros 32 bytes (Alfa y Rojo)
                gb_bloque = datos_val[
                    pos_cursor + 32 : pos_cursor + 64
                ]  # Siguientes 32 bytes (Verde y Azul)
                pos_cursor += 64

                for i in range(16):
                    rojo_val = ar_bloque[i * 2 + 1]
                    verde_val = gb_bloque[i * 2]
                    azul_val = gb_bloque[i * 2 + 1]
                    px = bx + (i % 4)
                    py = by + (i // 4)

                    if py < alto_val and px < ancho_val:
                        pixeles_matriz[py][px] = (rojo_val, verde_val, azul_val)
    elif formato_tx == 0x5:
        # Formato C8 indexado con paleta de 8 bits (bloques 8x4)
        if len(datos_val) < 8:
            return False

        pal_fmt, _, pal_cnt = struct.unpack_from(">IHH", datos_val, 0)
        pos_cursor = 8
        paleta_lista = []

        for _ in range(pal_cnt):
            val_pal = struct.unpack_from(">H", datos_val, pos_cursor)[0]
            pos_cursor += 2
            paleta_lista.append(
                color_565_a_rgb(val_pal) if pal_fmt == 1 else color_5a3_a_rgb(val_pal)
            )

        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break

                        idx_pal = datos_val[pos_cursor]
                        pos_cursor += 1

                        if (
                            by + py < alto_val
                            and bx + px < ancho_val
                            and idx_pal < len(paleta_lista)
                        ):
                            pixeles_matriz[by + py][bx + px] = paleta_lista[idx_pal]
    elif formato_tx == 0x4:
        # Formato C4 indexado con paleta de 4 bits (bloques 8x8)
        if len(datos_val) < 8:
            return False

        pal_fmt, _, pal_cnt = struct.unpack_from(">IHH", datos_val, 0)
        pos_cursor = 8
        paleta_lista = []

        for _ in range(pal_cnt):
            val_pal = struct.unpack_from(">H", datos_val, pos_cursor)[0]
            pos_cursor += 2
            paleta_lista.append(
                color_565_a_rgb(val_pal) if pal_fmt == 1 else color_5a3_a_rgb(val_pal)
            )

        for by in range(0, alto_val, 8):
            for bx in range(0, ancho_val, 8):
                for py in range(8):
                    for px in range(0, 8, 2):
                        if pos_cursor >= len(datos_val):
                            break

                        byte_val = datos_val[pos_cursor]
                        pos_cursor += 1
                        i0 = (byte_val >> 4) & 0xF
                        i1 = byte_val & 0xF

                        if (
                            by + py < alto_val
                            and bx + px < ancho_val
                            and i0 < len(paleta_lista)
                        ):
                            pixeles_matriz[by + py][bx + px] = paleta_lista[i0]
                        if (
                            by + py < alto_val
                            and bx + px + 1 < ancho_val
                            and i1 < len(paleta_lista)
                        ):
                            pixeles_matriz[by + py][bx + px + 1] = paleta_lista[i1]
    elif formato_tx == 0x3:
        # Formato IA8 escala de grises con alfa (bloques 4x4)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 1 >= len(datos_val):
                            break

                        gris_val = datos_val[pos_cursor + 1]
                        pos_cursor += 2

                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py][bx + px] = (
                                gris_val,
                                gris_val,
                                gris_val,
                            )
    elif formato_tx == 0x2:
        # Formato IA4 escala de grises con alfa de 4 bits (bloques 8x4)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break

                        gris_val = (datos_val[pos_cursor] & 0xF) * 17
                        pos_cursor += 1

                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py][bx + px] = (
                                gris_val,
                                gris_val,
                                gris_val,
                            )
    elif formato_tx == 0x1:
        # Formato I8 escala de grises (bloques 8x4)
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break

                        gris_val = datos_val[pos_cursor]  # Leer intensidad de 8 bits
                        pos_cursor += 1

                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py][bx + px] = (
                                gris_val,
                                gris_val,
                                gris_val,
                            )
    elif formato_tx == 0x0:
        # Formato I4 escala de grises de 4 bits (bloques 8x8)
        for by in range(0, alto_val, 8):
            for bx in range(0, ancho_val, 8):
                for py in range(8):
                    for px in range(0, 8, 2):
                        if pos_cursor >= len(datos_val):
                            break

                        byte_val = datos_val[pos_cursor]  # Leer byte con dos píxeles
                        pos_cursor += 1

                        for sub_idx, nibble_val in enumerate(
                            ((byte_val >> 4) & 0xF, byte_val & 0xF)
                        ):
                            gris_val = nibble_val * 17  # Escalar de 0-15 a 0-255

                            if by + py < alto_val and bx + px + sub_idx < ancho_val:
                                pixeles_matriz[by + py][bx + px + sub_idx] = (
                                    gris_val,
                                    gris_val,
                                    gris_val,
                                )
    else:
        return False

    header_bmp = crear_header_bmp(ancho_val, alto_val)  # Construir cabecera BMP

    # Escribir archivo BMP resultante en disco
    with open(ruta_salida, "wb") as archivo_bmp:
        archivo_bmp.write(header_bmp)  # Escribir cabecera

        # Guardar filas de abajo hacia arriba en orden BGR
        for y_val in range(alto_val - 1, -1, -1):
            for x_val in range(ancho_val):
                rojo_val, verde_val, azul_val = pixeles_matriz[y_val][x_val]
                archivo_bmp.write(bytes([azul_val, verde_val, rojo_val]))

    return True


# FUNCIONES DE DESCOMPRESIÓN LZO1X (MREA METROID PRIME 2)
# Descomprime un fragmento LZO1X crudo hacia un arreglo de bytes
def descomprimir_chunk_lzo1x(src):
    out = bytearray()
    ip = 0
    n = len(src)
    if n == 0:
        return bytes(out)

    t = -1
    if src[0] > 17:
        t = src[ip] - 17
        ip += 1
        out.extend(src[ip : ip + t])
        ip += t
        if t < 4:
            t = src[ip]
            ip += 1
        else:
            t = src[ip]
            ip += 1
            if t < 16:
                m_pos = len(out) - (1 + 0x0800) - (t >> 2) - (src[ip] << 2)
                ip += 1
                out.append(out[m_pos])
                out.append(out[m_pos + 1])
                out.append(out[m_pos + 2])
                t_rem = src[ip - 2] & 3
                if t_rem != 0:
                    out.extend(src[ip : ip + t_rem])
                    ip += t_rem
                    t = src[ip]
                    ip += 1
                else:
                    t = -1

    eof_alcanzado = False
    while ip <= n and not eof_alcanzado:
        if t == -1:
            if ip >= n:
                break
            t = src[ip]
            ip += 1
            if t < 16:
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 15 + src[ip]
                    ip += 1
                out.extend(src[ip : ip + t + 3])
                ip += t + 3
                if ip >= n:
                    break
                t = src[ip]
                ip += 1
                if t < 16:
                    m_pos = len(out) - (1 + 0x0800) - (t >> 2) - (src[ip] << 2)
                    ip += 1
                    out.append(out[m_pos])
                    out.append(out[m_pos + 1])
                    out.append(out[m_pos + 2])
                    t_rem = src[ip - 2] & 3
                    if t_rem != 0:
                        out.extend(src[ip : ip + t_rem])
                        ip += t_rem
                        if ip >= n:
                            break
                        t = src[ip]
                        ip += 1
                        continue
                    t = -1
                    continue
        while True:
            if t >= 64:
                m_pos = len(out) - 1 - ((t >> 2) & 7) - (src[ip] << 3)
                ip += 1
                t = (t >> 5) - 1
            elif t >= 32:
                t &= 31
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 31 + src[ip]
                    ip += 1
                m_pos = len(out) - 1 - ((src[ip] >> 2) + (src[ip + 1] << 6))
                ip += 2
            elif t >= 16:
                m_pos = len(out) - ((t & 8) << 11)
                t &= 7
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 7 + src[ip]
                    ip += 1
                m_pos -= (src[ip] >> 2) + (src[ip + 1] << 6)
                ip += 2
                if m_pos == len(out):
                    eof_alcanzado = True
                    break
                m_pos -= 0x4000
            else:
                m_pos = len(out) - 1 - (t >> 2) - (src[ip] << 2)
                ip += 1
                t = 0
            for _ in range(t + 2):
                out.append(out[m_pos])
                m_pos += 1
            t_rem = src[ip - 2] & 3
            if t_rem == 0:
                t = -1
                break
            out.extend(src[ip : ip + t_rem])
            ip += t_rem
            if ip >= n:
                eof_alcanzado = True
                break
            t = src[ip]
            ip += 1

    return bytes(out)


# Descomprime un bloque segmentado LZO de Metroid Prime 2
def descomprimir_bloque_mp2(flujo_bloque, tam_descomp_esperado):
    if len(flujo_bloque) >= 2:
        primer_u16 = struct.unpack_from(">H", flujo_bloque, 0)[0] & 0x7FFF
        if primer_u16 == 0 or primer_u16 > len(flujo_bloque) - 2:
            return descomprimir_chunk_lzo1x(flujo_bloque)[:tam_descomp_esperado]

    salida = bytearray()
    pos = 0
    limite = len(flujo_bloque)

    while len(salida) < tam_descomp_esperado and pos + 2 <= limite:
        tam_chunk_raw = struct.unpack_from(">H", flujo_bloque, pos)[0]
        pos += 2
        es_raw = bool(tam_chunk_raw & 0x8000)
        tam_chunk = tam_chunk_raw & 0x7FFF
        if tam_chunk == 0 or pos + tam_chunk > limite:
            break
        datos_chunk = flujo_bloque[pos : pos + tam_chunk]
        pos += tam_chunk
        tam_objetivo = min(0x4000, tam_descomp_esperado - len(salida))
        if es_raw or tam_chunk == tam_objetivo:
            salida.extend(datos_chunk)
        else:
            salida.extend(descomprimir_chunk_lzo1x(datos_chunk))

    return bytes(salida[:tam_descomp_esperado])


# FUNCIONES AUXILIARES DE BÚSQUEDA RECURSIVA, GESTIÓN DE ESCENA Y RUTAS
# Resuelve variables de entorno de Windows como %USERNAME% en las rutas leídas del TXT
def resolver_ruta_windows(texto_ruta):
    ruta_limpia = texto_ruta.strip().strip('"')
    ruta_expandida = os.path.expandvars(ruta_limpia)
    return ruta_expandida


# Indexa de forma recursiva todos los archivos dentro de search_folder para localizarlos rápidamente por nombre
def indexar_carpeta_busqueda(carpeta_raiz):
    global indice_archivos_busqueda
    indice_archivos_busqueda = {}
    if carpeta_raiz is None or not carpeta_raiz.is_dir():
        return
    # Recorrer directorio raíz y todas sus subcarpetas uno a uno
    for dir_actual, subdirs, archivos in os.walk(carpeta_raiz):
        subdirs.sort()  # Mantener orden alfabético secuencial
        archivos.sort()
        ruta_dir = pathlib.Path(dir_actual)
        for nombre_archivo in archivos:
            clave_lower = nombre_archivo.lower()
            if clave_lower not in indice_archivos_busqueda:
                indice_archivos_busqueda[clave_lower] = ruta_dir / nombre_archivo


# Busca un archivo por su nombre exacto (sin importar mayúsculas/minúsculas) en el índice recursivo
def buscar_archivo_recursivo(nombre_archivo):
    if not indice_archivos_busqueda:
        return None
    return indice_archivos_busqueda.get(nombre_archivo.lower(), None)


# Reinicia las listas acumuladoras para comenzar una nueva escena Name:
def reiniciar_escena():
    global escena_vertices, escena_uvs, escena_normales, escena_grupos, escena_materiales, escena_archivos_fallidos
    escena_vertices = []
    escena_uvs = []
    escena_normales = []
    escena_grupos = []
    escena_materiales = []
    escena_archivos_fallidos = []


# Limpia caracteres inválidos para nombres de archivos o carpetas en Windows
def sanitizar_nombre(nombre_raw):
    caracteres_invalidos = '<>:"/\\|?*'
    nombre_limpio = "".join(
        "_" if c in caracteres_invalidos else c for c in nombre_raw
    )
    return nombre_limpio.strip()


# Determina la carpeta destino de texturas y la ruta relativa a escribir en el MTL
def obtener_destino_texturas(dir_salida_obj):
    tex_path = pathlib.Path(textures_folder_name)
    # Si se indicó una ruta absoluta, usarla directamente; si es nombre de subcarpeta (ej. "TXTR"), crearla junto al OBJ
    if tex_path.is_absolute():
        dir_salida_tex = tex_path / dir_salida_obj.name
        prefijo_mtl = str(dir_salida_tex.resolve()).replace("\\", "/")
    else:
        dir_salida_tex = dir_salida_obj / tex_path
        prefijo_mtl = tex_path.as_posix()
    return dir_salida_tex, prefijo_mtl


# Convierte una textura TXTR localizada recursivamente hacia la carpeta de texturas del OBJ y devuelve la ruta para el MTL
def procesar_textura_escena(nombre_hex, dir_salida_obj):
    archivo_txtr = buscar_archivo_recursivo(f"{nombre_hex}.txtr")
    if not archivo_txtr or not archivo_txtr.is_file():
        return None
    dir_salida_tex, prefijo_mtl = obtener_destino_texturas(dir_salida_obj)
    dir_salida_tex.mkdir(
        parents=True, exist_ok=True
    )  # Crear carpeta destino de texturas si no existe
    nombre_bmp = f"{nombre_hex}.bmp"
    ruta_bmp = dir_salida_tex / nombre_bmp
    # Evitar reconvertir si la textura ya fue extraída para esta escena
    if not ruta_bmp.is_file():
        if not txtr_a_bmp(archivo_txtr, ruta_bmp):
            return None
    return f"{prefijo_mtl}/{nombre_bmp}"


# Guarda los archivos OBJ y MTL de la escena actual e imprime el resultado consolidado en terminal
def finalizar_y_reportar_escena():
    if not nombre_escena_actual:
        return
    guardado_ok = False
    if (
        models_folder is not None
        and textures_folder_name
        and escena_vertices
        and escena_grupos
    ):
        nombre_limpio = sanitizar_nombre(nombre_escena_actual)
        dir_salida_obj = (
            models_folder / nombre_limpio
        )  # Subcarpeta destino para OBJ, MTL y carpeta de texturas
        dir_salida_obj.mkdir(
            parents=True, exist_ok=True
        )  # Crear directorio si no existe
        ruta_obj = (
            dir_salida_obj / f"{nombre_limpio}.obj"
        )  # Ruta de salida del archivo OBJ
        ruta_mtl = (
            dir_salida_obj / f"{nombre_limpio}.mtl"
        )  # Ruta de salida del archivo MTL
        # Escribir archivo de materiales MTL plano sin efectos
        with open(ruta_mtl, "w", encoding="utf-8") as archivo_mtl:
            archivo_mtl.write(f"# Materials for {nombre_limpio}\n\n")
            for nombre_mat, ruta_tex_mtl in escena_materiales:
                archivo_mtl.write(f"newmtl {nombre_mat}\n")
                archivo_mtl.write("Ka 1.000000 1.000000 1.000000\n")
                archivo_mtl.write("Kd 1.000000 1.000000 1.000000\n")
                archivo_mtl.write("Ks 0.000000 0.000000 0.000000\n")
                archivo_mtl.write("d 1.000000\n")
                archivo_mtl.write("illum 0\n")
                if ruta_tex_mtl:
                    archivo_mtl.write(f"map_Kd {ruta_tex_mtl}\n")
                archivo_mtl.write("\n")
        # Escribir archivo de geometría OBJ unificado
        with open(ruta_obj, "w", encoding="utf-8") as archivo_obj:
            archivo_obj.write(f"# Exported scene: {nombre_limpio}\n")
            archivo_obj.write(f"mtllib {nombre_limpio}.mtl\n\n")
            # Escribir posiciones de vértices globales
            for x_val, y_val, z_val in escena_vertices:
                archivo_obj.write(f"v {x_val:.6f} {y_val:.6f} {z_val:.6f}\n")
            archivo_obj.write("\n")
            # Escribir coordenadas UV globales
            for u_val, v_val in escena_uvs:
                archivo_obj.write(f"vt {u_val:.6f} {v_val:.6f}\n")
            archivo_obj.write("\n")
            # Escribir vectores normales globales
            for nx_val, ny_val, nz_val in escena_normales:
                archivo_obj.write(f"vn {nx_val:.6f} {ny_val:.6f} {nz_val:.6f}\n")
            archivo_obj.write("\n")
            # Escribir grupos y caras por material de cada archivo aportado a la escena
            for nombre_grupo, caras_por_mat in escena_grupos:
                archivo_obj.write(f"g {nombre_grupo}\n")
                for nombre_mat, lista_tris in caras_por_mat.items():
                    if not lista_tris:
                        continue
                    archivo_obj.write(f"usemtl {nombre_mat}\n")
                    for v1, v2, v3 in lista_tris:
                        partes_cara = []
                        for v_i, t_i, n_i in (v1, v2, v3):
                            t_str = str(t_i) if t_i is not None else ""
                            n_str = str(n_i) if n_i is not None else ""
                            if t_str or n_str:
                                partes_cara.append(f"{v_i}/{t_str}/{n_str}")
                            else:
                                partes_cara.append(f"{v_i}")
                        archivo_obj.write(f"f {' '.join(partes_cara)}\n")
                archivo_obj.write("\n")
        guardado_ok = True
    # Imprimir estado consolidado de la escena en terminal (con -> y paréntesis en FAILED)
    if guardado_ok and not escena_archivos_fallidos:
        print(f"{nombre_escena_actual} -> processed", flush=True)
    else:
        if escena_archivos_fallidos:
            lista_fallos = ", ".join(escena_archivos_fallidos)
            print(f"{nombre_escena_actual} -> FAILED ({lista_fallos})", flush=True)
        else:
            print(f"{nombre_escena_actual} -> FAILED", flush=True)


# FUNCIONES DE DECODIFICACIÓN CMDL (PRIME 1, 2 Y 3)
# Elimina los bytes nulos de relleno (padding) al final de una sección alineada a 32 bytes
def limpiar_padding_seccion(datos_seccion, tamano_elemento):
    if tamano_elemento <= 0:
        return datos_seccion
    longitud_valida = (len(datos_seccion) // tamano_elemento) * tamano_elemento
    return datos_seccion[:longitud_valida]


# Extrae la máscara de atributos de vértice y los índices de textura de un material (Prime 1 y 2)
def parsear_atributos_material(mat_datos, offset_val):
    flags_mat, cant_tex = struct.unpack_from(
        ">II", mat_datos, offset_val
    )  # Leer banderas y conteo de texturas
    indices_tex = struct.unpack_from(
        f">{cant_tex}I", mat_datos, offset_val + 8
    )  # Leer índices de texturas
    pos_cursor = (
        offset_val + 8 + (cant_tex * 4)
    )  # Avanzar tras la lista de texturas
    atributos_vtx = struct.unpack_from(">I", mat_datos, pos_cursor)[
        0
    ]  # Leer máscara de atributos de vértice
    return atributos_vtx, indices_tex


# Calcula el tamaño en bytes de cada vértice GX y los desplazamientos (Prime 1 y 2)
def obtener_stride_y_offsets(atributos_vtx):
    offset_bytes = 0  # Acumulador de tamaño de vértice
    offsets_dict = {"pos": None, "norm": None, "uv0": None}  # Diccionario de desplazamientos

    if atributos_vtx & 0x01000000:
        offset_bytes += 1
    for bit_idx in range(25, 32):
        if atributos_vtx & (1 << bit_idx):
            offset_bytes += 1

    tipo_pos = atributos_vtx & 0x0003
    if tipo_pos:
        offsets_dict["pos"] = offset_bytes
        offset_bytes += 2 if tipo_pos == 3 else 1

    tipo_norm = (atributos_vtx >> 2) & 0x0003
    if tipo_norm:
        offsets_dict["norm"] = offset_bytes
        offset_bytes += 2 if tipo_norm == 3 else 1

    tipo_col_0 = (atributos_vtx >> 4) & 0x0003
    if tipo_col_0:
        offsets_dict["col0"] = offset_bytes
        offset_bytes += 2 if tipo_col_0 == 3 else 1

    tipo_col_1 = (atributos_vtx >> 6) & 0x0003
    if tipo_col_1:
        offset_bytes += 2 if tipo_col_1 == 3 else 1

    for uv_idx in range(8):
        tipo_uv = (atributos_vtx >> (8 + uv_idx * 2)) & 0x0003
        if tipo_uv:
            if uv_idx == 0:
                offsets_dict["uv0"] = offset_bytes
            offset_bytes += 2 if tipo_uv == 3 else 1

    return offset_bytes, offsets_dict


# Extrae máscara de vértices e ID de textura de 64 bits de un material en Metroid Prime 3
def parsear_material_mp3(mat_datos, offset_val, fin_mat):
    atributos_vtx = struct.unpack_from(">I", mat_datos, offset_val + 12)[
        0
    ]  # Leer máscara de atributos en +0x0C
    pos_cursor = (
        offset_val + 28
    )  # Inicio de bloques etiquetados (PASS, INT, END) tras cabecera de 28 bytes
    id_tex_principal = None  # Identificador hexadecimal de 64 bits de la textura difusa
    id_tex_respaldo = None  # Identificador alternativo si el material no usa subtipo CLR

    while pos_cursor + 8 <= fin_mat:
        etiqueta_bloque = mat_datos[
            pos_cursor : pos_cursor + 4
        ]  # Leer etiqueta de 4 caracteres
        pos_cursor += 4

        if etiqueta_bloque == b"END ":
            break
        elif etiqueta_bloque == b"PASS":
            tamano_pass = struct.unpack_from(">I", mat_datos, pos_cursor)[
                0
            ]  # Tamaño del bloque PASS
            sub_tipo = mat_datos[
                pos_cursor + 4 : pos_cursor + 8
            ]  # Subtipo de capa (CLR, DIFF, INCA, etc.)

            if tamano_pass >= 16 and (pos_cursor + 12) <= fin_mat:
                id_tex_64 = struct.unpack_from(">Q", mat_datos, pos_cursor + 12)[0]
                hex_str = f"{id_tex_64:016x}"
                if id_tex_64 != 0 and id_tex_64 != 0xFFFFFFFFFFFFFFFF:
                    if sub_tipo in (b"CLR ", b"DIFF") and id_tex_principal is None:
                        id_tex_principal = hex_str
                    elif id_tex_respaldo is None:
                        id_tex_respaldo = hex_str

            pos_cursor += 4 + tamano_pass
        elif etiqueta_bloque == b"INT ":
            tamano_int = struct.unpack_from(">I", mat_datos, pos_cursor + 4)[
                0
            ]  # Tamaño del bloque INT
            pos_cursor += 8 + tamano_int
        else:
            break

    return atributos_vtx, (id_tex_principal if id_tex_principal else id_tex_respaldo)


# Calcula el tamaño en bytes de cada vértice GX y los desplazamientos (Metroid Prime 3)
def obtener_stride_y_offsets_mp3(atributos_vtx):
    offset_bytes = 0  # Acumulador de tamaño de vértice
    offsets_dict = {"pos": None, "norm": None, "uv0": None}  # Diccionario de desplazamientos

    if atributos_vtx & 0x01000000:
        offset_bytes += 2

    tipo_pos = atributos_vtx & 0x0003
    if tipo_pos:
        offsets_dict["pos"] = offset_bytes
        offset_bytes += 2 if tipo_pos == 3 else 1

    tipo_norm = (atributos_vtx >> 2) & 0x0003
    if tipo_norm:
        offsets_dict["norm"] = offset_bytes
        offset_bytes += 2 if tipo_norm == 3 else 1

    tipo_col_0 = (atributos_vtx >> 4) & 0x0003
    if tipo_col_0:
        offset_bytes += 2 if tipo_col_0 == 3 else 1

    tipo_col_1 = (atributos_vtx >> 6) & 0x0003
    if tipo_col_1:
        offset_bytes += 2 if tipo_col_1 == 3 else 1

    for uv_idx in range(8):
        tipo_uv = (atributos_vtx >> (8 + uv_idx * 2)) & 0x0003
        if tipo_uv:
            if uv_idx == 0:
                offsets_dict["uv0"] = offset_bytes
            offset_bytes += 2 if tipo_uv == 3 else 1

    return offset_bytes, offsets_dict


# Lee un archivo CMDL y acumula su geometría, materiales y texturas en la escena actual
def anexar_cmdl_a_escena(ruta_cmdl):
    if not nombre_escena_actual or models_folder is None or not textures_folder_name:
        return False

    with open(ruta_cmdl, "rb") as archivo_cmdl:
        datos_binarios = archivo_cmdl.read()  # Cargar contenido completo en memoria

    if len(datos_binarios) < 0x2C:
        return False

    magic_num, version_cmdl, flags_cmdl = struct.unpack_from(
        ">III", datos_binarios, 0x00
    )  # Leer cabecera inicial
    if magic_num != 0xDEADBABE:
        return False

    cant_secciones, cant_mat_sets = struct.unpack_from(
        ">II", datos_binarios, 0x24
    )  # Leer conteo de secciones
    if len(datos_binarios) < 0x2C + (cant_secciones * 4):
        return False

    tamanos_secciones = struct.unpack_from(
        f">{cant_secciones}I", datos_binarios, 0x2C
    )  # Leer tabla de tamaños
    fin_cabecera = 0x2C + (cant_secciones * 4)  # Calcular fin de tabla de tamaños
    offset_actual = (fin_cabecera + 31) & ~31  # Alinear inicio de datos a 32 bytes

    secciones_crudas = []  # Lista temporal de bloques alineados
    for tamano_sec in tamanos_secciones:
        secciones_crudas.append(
            datos_binarios[offset_actual : offset_actual + tamano_sec]
        )
        offset_actual += tamano_sec

    base_geo = (
        1 if version_cmdl >= 5 else cant_mat_sets
    )  # En MP3 todos los material sets van en secs[0]
    indice_offsets_sup = (base_geo + 4) if version_cmdl >= 5 else (base_geo + 5)

    # Validar que existan todas las secciones necesarias
    if len(secciones_crudas) <= indice_offsets_sup:
        return False

    sec_materiales = secciones_crudas[0]
    sec_vertices = limpiar_padding_seccion(secciones_crudas[base_geo], 12)
    es_norm_comprimida = bool(flags_cmdl & 0x2) or (version_cmdl == 4)
    tamano_normal = 6 if es_norm_comprimida else 12
    sec_normales = limpiar_padding_seccion(
        secciones_crudas[base_geo + 1], tamano_normal
    )
    sec_uv_float = limpiar_padding_seccion(secciones_crudas[base_geo + 3], 8)
    sec_offsets_sup = secciones_crudas[indice_offsets_sup]

    if len(sec_offsets_sup) < 4:
        return False

    cant_superficies = struct.unpack_from(">I", sec_offsets_sup, 0)[0]
    indice_primera_sup = indice_offsets_sup + 1
    if (
        cant_superficies == 0
        or len(secciones_crudas) < indice_primera_sup + cant_superficies
    ):
        return False

    secciones_superficies = [
        secciones_crudas[indice_primera_sup + sup_idx]
        for sup_idx in range(cant_superficies)
    ]

    nombre_limpio = sanitizar_nombre(nombre_escena_actual)
    dir_salida_obj = models_folder / nombre_limpio
    id_archivo = ruta_cmdl.stem

    # Desplazamientos acumulados actuales para no colisionar índices en el OBJ unificado
    offset_v = len(escena_vertices)
    offset_vt = len(escena_uvs)
    offset_vn = len(escena_normales)

    atributos_mat = []  # Lista de máscaras de vértices por material del CMDL actual
    nombres_mat_local = {}  # Mapa de índice local a nombre único de material en el MTL

    # Decodificar materiales según versión (Prime 3 vs Prime 1/2)
    if version_cmdl >= 5:
        cant_mat = struct.unpack_from(">I", sec_materiales, 0x00)[0]
        cursor_mat = 4
        for idx_mat in range(cant_mat):
            if cursor_mat + 4 > len(sec_materiales):
                break
            tamano_mat = struct.unpack_from(">I", sec_materiales, cursor_mat)[0]
            cursor_mat += 4
            fin_bloque_mat = cursor_mat + tamano_mat
            atrib_vtx, nombre_hex = parsear_material_mp3(
                sec_materiales, cursor_mat, fin_bloque_mat
            )
            atributos_mat.append(atrib_vtx)
            ruta_tex_mtl = (
                procesar_textura_escena(nombre_hex, dir_salida_obj)
                if nombre_hex
                else None
            )
            nombre_mat_unico = f"Mat_{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            escena_materiales.append((nombre_mat_unico, ruta_tex_mtl))
            cursor_mat = fin_bloque_mat
    else:
        cant_tex = struct.unpack_from(">I", sec_materiales, 0x00)[0]
        ids_tex = struct.unpack_from(f">{cant_tex}I", sec_materiales, 0x04)
        rutas_tex_local = {}
        for idx_tex, id_tex in enumerate(ids_tex):
            nombre_hex = f"{id_tex:08x}"
            ruta_tex = procesar_textura_escena(nombre_hex, dir_salida_obj)
            if ruta_tex:
                rutas_tex_local[idx_tex] = ruta_tex
        pos_tabla_mat = 4 + (cant_tex * 4)
        cant_mat = struct.unpack_from(">I", sec_materiales, pos_tabla_mat)[0]
        offsets_fin_mat = struct.unpack_from(
            f">{cant_mat}I", sec_materiales, pos_tabla_mat + 4
        )
        cursor_mat = pos_tabla_mat + 4 + (cant_mat * 4)
        offset_base_mat = cursor_mat
        for idx_mat, offset_fin in enumerate(offsets_fin_mat):
            atrib_vtx, indices_t = parsear_atributos_material(
                sec_materiales, cursor_mat
            )
            atributos_mat.append(atrib_vtx)
            ruta_tex_mtl = (
                rutas_tex_local.get(indices_t[0], None)
                if len(indices_t) > 0
                else None
            )
            nombre_mat_unico = f"Mat{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            escena_materiales.append((nombre_mat_unico, ruta_tex_mtl))
            cursor_mat = offset_base_mat + offset_fin

    # Decodificar vértices rotando -90 grados en X (Z-up de Metroid Prime -> Y-up estándar)
    verts_local = [
        (x, z, -y)
        for x, y, z in (
            struct.unpack_from(">fff", sec_vertices, i * 12)
            for i in range(len(sec_vertices) // 12)
        )
    ]
    escena_vertices.extend(verts_local)

    norms_local = []
    if es_norm_comprimida:
        for i in range(len(sec_normales) // 6):
            nx, ny, nz = struct.unpack_from(">hhh", sec_normales, i * 6)
            norms_local.append((nx / 32768.0, nz / 32768.0, -(ny / 32768.0)))
    else:
        norms_local = [
            (nx, nz, -ny)
            for nx, ny, nz in (
                struct.unpack_from(">fff", sec_normales, i * 12)
                for i in range(len(sec_normales) // 12)
            )
        ]
    escena_normales.extend(norms_local)

    uvs_local = []
    for i in range(len(sec_uv_float) // 8):
        u_val, v_val = struct.unpack_from(">ff", sec_uv_float, i * 8)
        uvs_local.append((u_val, 1.0 - v_val))
    escena_uvs.extend(uvs_local)

    caras_por_mat = {}  # Diccionario de triángulos agrupados por nombre de material único
    inicio_dl = (
        0x40
        if version_cmdl >= 5
        else (((0x2C if version_cmdl == 2 else 0x30) + 31) & ~31)
    )

    # Procesar cada superficie del CMDL
    for sec_sup in secciones_superficies:
        if len(sec_sup) < inicio_dl:
            continue
        idx_mat = struct.unpack_from(">I", sec_sup, 0x0C)[0]
        nombre_mat_unico = nombres_mat_local.get(
            idx_mat, f"Mat{id_archivo}{idx_mat}"
        )
        if nombre_mat_unico not in caras_por_mat:
            caras_por_mat[nombre_mat_unico] = []
        vtx_attr = (
            atributos_mat[idx_mat]
            if idx_mat < len(atributos_mat)
            else (0x030F if version_cmdl >= 5 else 0x000F)
        )
        stride_val, offsets_attr = (
            obtener_stride_y_offsets_mp3(vtx_attr)
            if version_cmdl >= 5
            else obtener_stride_y_offsets(vtx_attr)
        )
        if stride_val == 0 or offsets_attr["pos"] is None:
            continue
        pos_dl = inicio_dl
        fin_dl = len(sec_sup)
        while pos_dl < fin_dl:
            opcode_gx = sec_sup[pos_dl]
            pos_dl += 1
            if opcode_gx == 0x00:
                break
            tipo_primitiva = opcode_gx & 0xF8
            if pos_dl + 2 > fin_dl:
                break
            cant_verts = struct.unpack_from(">H", sec_sup, pos_dl)[0]
            pos_dl += 2
            verts_primitiva = []
            for iter_val in range(cant_verts):
                if pos_dl + stride_val > fin_dl:
                    break
                v_idx = (
                    struct.unpack_from(">H", sec_sup, pos_dl + offsets_attr["pos"])[0]
                    + 1
                    + offset_v
                )
                n_idx = (
                    (
                        struct.unpack_from(
                            ">H", sec_sup, pos_dl + offsets_attr["norm"]
                        )[0]
                        + 1
                        + offset_vn
                    )
                    if offsets_attr["norm"] is not None and len(norms_local) > 0
                    else None
                )
                t_idx = (
                    (
                        struct.unpack_from(
                            ">H", sec_sup, pos_dl + offsets_attr["uv0"]
                        )[0]
                        + 1
                        + offset_vt
                    )
                    if offsets_attr["uv0"] is not None and len(uvs_local) > 0
                    else None
                )
                verts_primitiva.append((v_idx, t_idx, n_idx))
                pos_dl += stride_val
            triangulos_lista = []
            if tipo_primitiva == 0x90:
                for i in range(0, len(verts_primitiva) - 2, 3):
                    triangulos_lista.append(
                        (verts_primitiva[i], verts_primitiva[i + 1], verts_primitiva[i + 2])
                    )
            elif tipo_primitiva == 0x98:
                for i in range(len(verts_primitiva) - 2):
                    if i % 2 == 0:
                        triangulos_lista.append(
                            (
                                verts_primitiva[i],
                                verts_primitiva[i + 1],
                                verts_primitiva[i + 2],
                            )
                        )
                    else:
                        triangulos_lista.append(
                            (
                                verts_primitiva[i + 1],
                                verts_primitiva[i],
                                verts_primitiva[i + 2],
                            )
                        )
            elif tipo_primitiva == 0xA0:
                for i in range(1, len(verts_primitiva) - 1):
                    triangulos_lista.append(
                        (verts_primitiva[0], verts_primitiva[i], verts_primitiva[i + 1])
                    )
            caras_por_mat[nombre_mat_unico].extend(triangulos_lista)

    escena_grupos.append((f"CMDL{id_archivo}", caras_por_mat))
    return True


# FUNCIONES DE DECODIFICACIÓN MREA (PRIME 1, 2 Y 3)
# Calcula el tamaño en bytes de cada vértice GX y los desplazamientos de posición, normal y UV difuso
def obtener_stride_y_offsets_mrea(atributos_vtx, usa_lightmap, es_mp3):
    offset_bytes = 0  # Acumulador de tamaño de vértice
    offsets_dict = {"pos": None, "norm": None, "uv_dif": None}  # Diccionario de desplazamientos

    if es_mp3:
        if atributos_vtx & 0x01000000:
            offset_bytes += 2
    else:
        if atributos_vtx & 0x01000000:
            offset_bytes += 1
        for bit_idx in range(25, 32):
            if atributos_vtx & (1 << bit_idx):
                offset_bytes += 1

    tipo_pos = atributos_vtx & 0x0003
    if tipo_pos:
        offsets_dict["pos"] = offset_bytes
        offset_bytes += 2 if tipo_pos == 3 else 1

    tipo_norm = (atributos_vtx >> 2) & 0x0003
    if tipo_norm:
        offsets_dict["norm"] = offset_bytes
        offset_bytes += 2 if tipo_norm == 3 else 1

    tipo_col_0 = (atributos_vtx >> 4) & 0x0003
    if tipo_col_0:
        offset_bytes += 2 if tipo_col_0 == 3 else 1

    tipo_col_1 = (atributos_vtx >> 6) & 0x0003
    if tipo_col_1:
        offset_bytes += 2 if tipo_col_1 == 3 else 1

    uv_objetivo = 1 if (usa_lightmap and not es_mp3) else 0
    for uv_idx in range(8):
        tipo_uv = (atributos_vtx >> (8 + uv_idx * 2)) & 0x0003
        if tipo_uv:
            if uv_idx == uv_objetivo:
                offsets_dict["uv_dif"] = offset_bytes
            offset_bytes += 2 if tipo_uv == 3 else 1

    return offset_bytes, offsets_dict


# Extrae banderas de lightmap, máscara de vértices e índices de textura de un material de MREA (Prime 1 y 2)
def parsear_material_mrea(mat_datos, offset_val, es_mp2):
    flags_mat, cant_tex = struct.unpack_from(
        ">II", mat_datos, offset_val
    )  # Leer banderas y conteo de texturas
    indices_tex = struct.unpack_from(
        f">{cant_tex}I", mat_datos, offset_val + 8
    )  # Leer índices de texturas
    pos_cursor = (
        offset_val + 8 + (cant_tex * 4)
    )  # Avanzar tras la lista de texturas
    atributos_vtx = struct.unpack_from(">I", mat_datos, pos_cursor)[
        0
    ]  # Leer máscara de atributos de vértice

    if es_mp2:
        usa_lightmap = bool(flags_mat & 0x00020000) and (cant_tex > 1)
    else:
        usa_lightmap = bool(flags_mat & 0x6000) and (cant_tex > 1)

    return usa_lightmap, atributos_vtx, indices_tex


# Lee un archivo MREA (Prime 1, 2 o 3) y acumula sus mallas, materiales y texturas en la escena actual
def anexar_mrea_a_escena(ruta_mrea):
    if not nombre_escena_actual or models_folder is None or not textures_folder_name:
        return False

    with open(ruta_mrea, "rb") as archivo_mrea:
        datos_binarios = archivo_mrea.read()  # Cargar contenido completo en memoria

    if len(datos_binarios) < 0x60:
        return False

    magic_num, version_mrea = struct.unpack_from(
        ">II", datos_binarios, 0x00
    )  # Leer firma mágica y versión
    if magic_num != 0xDEADBEEF or version_mrea not in (15, 21, 25, 30):
        return False

    es_mp2 = version_mrea in (21, 25)
    es_mp3 = version_mrea >= 30
    cant_mallas, cant_secciones = struct.unpack_from(">II", datos_binarios, 0x38)
    secciones_mrea = []

    # Descomprimir bloques LZO si es Metroid Prime 2 versión 25 (0x19)
    if version_mrea == 25:
        if len(datos_binarios) < 0x80:
            return False
        cant_secciones = struct.unpack_from(">I", datos_binarios, 0x40)[0] + 1
        cant_bloques = struct.unpack_from(">I", datos_binarios, 0x70)[0]
        offset_tamanos = 0x80
        offset_bloques = offset_tamanos + (cant_secciones * 4)
        fin_cabecera = offset_bloques + (cant_bloques * 16)
        if len(datos_binarios) < fin_cabecera:
            return False
        tamanos_secciones = struct.unpack_from(
            f">{cant_secciones}I", datos_binarios, offset_tamanos
        )
        bloques_info = []
        for b in range(cant_bloques):
            u0_buf, u1_descomp, u2_comp, u3_secs = struct.unpack_from(
                ">IIII", datos_binarios, offset_bloques + b * 16
            )
            bloques_info.append((u0_buf, u1_descomp, u2_comp, u3_secs))
        cursor_datos = (fin_cabecera + 31) & ~31
        buffer_descomprimido = bytearray()
        for u0_buf, u1_descomp, u2_comp, _ in bloques_info:
            if u1_descomp == 0:
                continue
            if u2_comp == 0 or u2_comp == u1_descomp:
                buffer_descomprimido.extend(
                    datos_binarios[cursor_datos : cursor_datos + u1_descomp]
                )
                cursor_datos += (u1_descomp + 31) & ~31
            else:
                pad_inicio = (32 - (u2_comp % 32)) % 32
                flujo_lzo = datos_binarios[
                    cursor_datos + pad_inicio : cursor_datos + pad_inicio + u2_comp
                ]
                cursor_datos += (u2_comp + 31) & ~31
                descomp = descomprimir_bloque_mp2(flujo_lzo, u1_descomp)
                buffer_descomprimido.extend(descomp)
        pos_sec = 0
        for tamano_sec in tamanos_secciones:
            secciones_mrea.append(
                bytes(buffer_descomprimido[pos_sec : pos_sec + tamano_sec])
            )
            pos_sec += tamano_sec
    else:
        # Lectura directa sin compresión para Prime 1 (15), Prime 2 demo/sin comprimir (21) y Prime 3 (30)
        offset_tamanos = (
            0x60 if version_mrea == 15 else (0x64 if version_mrea == 21 else 0x44)
        )
        if len(datos_binarios) < offset_tamanos + (cant_secciones * 4):
            return False
        tamanos_secciones = struct.unpack_from(
            f">{cant_secciones}I", datos_binarios, offset_tamanos
        )
        fin_cabecera = offset_tamanos + (cant_secciones * 4)
        offset_actual = (fin_cabecera + 31) & ~31
        for tamano_sec in tamanos_secciones:
            secciones_mrea.append(
                datos_binarios[offset_actual : offset_actual + tamano_sec]
            )
            offset_actual += tamano_sec

    if not secciones_mrea:
        return False

    nombre_limpio = sanitizar_nombre(nombre_escena_actual)
    dir_salida_obj = models_folder / nombre_limpio
    id_archivo = ruta_mrea.stem

    # Procesar sección 0 de texturas y materiales de la sala
    sec_mat = secciones_mrea[0]
    config_materiales = []
    nombres_mat_local = {}

    if es_mp3:
        cant_mat = struct.unpack_from(">I", sec_mat, 0x00)[0]
        cursor_mat = 4
        for idx_mat in range(cant_mat):
            if cursor_mat + 4 > len(sec_mat):
                break
            tamano_mat = struct.unpack_from(">I", sec_mat, cursor_mat)[0]
            cursor_mat += 4
            fin_bloque_mat = cursor_mat + tamano_mat
            atrib_vtx, nombre_hex = parsear_material_mp3(
                sec_mat, cursor_mat, fin_bloque_mat
            )
            config_materiales.append((False, atrib_vtx))
            ruta_tex_mtl = (
                procesar_textura_escena(nombre_hex, dir_salida_obj)
                if nombre_hex
                else None
            )
            nombre_mat_unico = f"Mat_{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            escena_materiales.append((nombre_mat_unico, ruta_tex_mtl))
            cursor_mat = fin_bloque_mat
    else:
        cant_tex = struct.unpack_from(">I", sec_mat, 0x00)[0]
        ids_tex = struct.unpack_from(f">{cant_tex}I", sec_mat, 0x04)
        rutas_tex_local = {}
        for idx_tex, id_tex in enumerate(ids_tex):
            nombre_hex = f"{id_tex:08x}"
            ruta_tex = procesar_textura_escena(nombre_hex, dir_salida_obj)
            if ruta_tex:
                rutas_tex_local[idx_tex] = ruta_tex
        pos_tabla_mat = 4 + (cant_tex * 4)
        cant_mat = struct.unpack_from(">I", sec_mat, pos_tabla_mat)[0]
        offsets_fin_mat = struct.unpack_from(
            f">{cant_mat}I", sec_mat, pos_tabla_mat + 4
        )
        cursor_mat = pos_tabla_mat + 4 + (cant_mat * 4)
        offset_base_mat = cursor_mat
        for idx_mat, offset_fin in enumerate(offsets_fin_mat):
            usa_lm, atrib_vtx, indices_t = parsear_material_mrea(
                sec_mat, cursor_mat, es_mp2
            )
            config_materiales.append((usa_lm, atrib_vtx))
            idx_difuso = 1 if usa_lm else 0
            ruta_tex_mtl = None
            if (
                len(indices_t) > idx_difuso
                and indices_t[idx_difuso] in rutas_tex_local
            ):
                ruta_tex_mtl = rutas_tex_local[indices_t[idx_difuso]]
            elif len(indices_t) > 0 and indices_t[0] in rutas_tex_local:
                ruta_tex_mtl = rutas_tex_local[indices_t[0]]
            nombre_mat_unico = f"Mat{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            escena_materiales.append((nombre_mat_unico, ruta_tex_mtl))
            cursor_mat = offset_base_mat + offset_fin

    idx_seccion = 1
    inicio_dl = 0x40 if es_mp3 else 0x60
    paso_cabecera_malla = 6 if version_mrea == 15 else 7

    # Recorrer cada World Model del MREA y anexarlo a la escena actual
    for idx_malla in range(cant_mallas):
        if idx_seccion + paso_cabecera_malla >= len(secciones_mrea):
            break
        sec_vtx = secciones_mrea[idx_seccion + 1]
        sec_norm = secciones_mrea[idx_seccion + 2]
        sec_uv = secciones_mrea[idx_seccion + 4]
        sec_sub_offsets = secciones_mrea[idx_seccion + paso_cabecera_malla]

        if len(sec_sub_offsets) < 4:
            break
        cant_submallas = struct.unpack_from(">I", sec_sub_offsets, 0)[0]
        idx_primera_sub = idx_seccion + paso_cabecera_malla + 1

        offset_v = len(escena_vertices)
        offset_vn = len(escena_normales)
        offset_vt = len(escena_uvs)

        # Decodificar vértices rotando -90 grados en X (Z-up de Metroid Prime -> Y-up estándar)
        cant_vtx = len(sec_vtx) // 12
        for i in range(cant_vtx):
            x_val, y_val, z_val = struct.unpack_from(">fff", sec_vtx, i * 12)
            escena_vertices.append((x_val, z_val, -y_val))

        # Decodificar normales solo en Prime 1 (en MP2 vienen comprimidas en int16)
        cant_norm = (
            len(sec_norm) // 12
            if (not es_mp2 and len(sec_norm) % 12 == 0 and len(sec_norm) > 0)
            else 0
        )
        for i in range(cant_norm):
            nx_val, ny_val, nz_val = struct.unpack_from(">fff", sec_norm, i * 12)
            escena_normales.append((nx_val, nz_val, -ny_val))

        cant_uv = len(sec_uv) // 8
        for i in range(cant_uv):
            u_val, v_val = struct.unpack_from(">ff", sec_uv, i * 8)
            escena_uvs.append((u_val, 1.0 - v_val))

        caras_por_mat = {}
        for idx_sub in range(cant_submallas):
            if idx_primera_sub + idx_sub >= len(secciones_mrea):
                break
            sec_sub = secciones_mrea[idx_primera_sub + idx_sub]
            if len(sec_sub) < inicio_dl:
                continue
            idx_mat = struct.unpack_from(">I", sec_sub, 0x0C)[0]
            nombre_mat_unico = nombres_mat_local.get(
                idx_mat, f"Mat{id_archivo}{idx_mat}"
            )
            if nombre_mat_unico not in caras_por_mat:
                caras_por_mat[nombre_mat_unico] = []
            usa_lm, vtx_attr = (
                config_materiales[idx_mat]
                if idx_mat < len(config_materiales)
                else (False, 0x000F)
            )
            stride_val, offsets_attr = obtener_stride_y_offsets_mrea(
                vtx_attr, usa_lm, es_mp3
            )
            if stride_val == 0 or offsets_attr["pos"] is None:
                continue
            pos_dl = inicio_dl
            fin_dl = len(sec_sub)
            while pos_dl < fin_dl:
                opcode_gx = sec_sub[pos_dl]
                pos_dl += 1
                if opcode_gx == 0x00:
                    break
                tipo_primitiva = opcode_gx & 0xF8
                if pos_dl + 2 > fin_dl:
                    break
                cant_verts = struct.unpack_from(">H", sec_sub, pos_dl)[0]
                pos_dl += 2
                verts_primitiva = []
                for iter_val in range(cant_verts):
                    if pos_dl + stride_val > fin_dl:
                        break
                    v_idx = (
                        struct.unpack_from(
                            ">H", sec_sub, pos_dl + offsets_attr["pos"]
                        )[0]
                        + 1
                        + offset_v
                    )
                    n_idx = (
                        (
                            struct.unpack_from(
                                ">H", sec_sub, pos_dl + offsets_attr["norm"]
                            )[0]
                            + 1
                            + offset_vn
                        )
                        if offsets_attr["norm"] is not None and cant_norm > 0
                        else None
                    )
                    t_idx = (
                        (
                            struct.unpack_from(
                                ">H", sec_sub, pos_dl + offsets_attr["uv_dif"]
                            )[0]
                            + 1
                            + offset_vt
                        )
                        if offsets_attr["uv_dif"] is not None and cant_uv > 0
                        else None
                    )
                    verts_primitiva.append((v_idx, t_idx, n_idx))
                    pos_dl += stride_val
                triangulos_lista = []
                if tipo_primitiva == 0x90:
                    for i in range(0, len(verts_primitiva) - 2, 3):
                        triangulos_lista.append(
                            (
                                verts_primitiva[i],
                                verts_primitiva[i + 1],
                                verts_primitiva[i + 2],
                            )
                        )
                elif tipo_primitiva == 0x98:
                    for i in range(len(verts_primitiva) - 2):
                        if i % 2 == 0:
                            triangulos_lista.append(
                                (
                                    verts_primitiva[i],
                                    verts_primitiva[i + 1],
                                    verts_primitiva[i + 2],
                                )
                            )
                        else:
                            triangulos_lista.append(
                                (
                                    verts_primitiva[i + 1],
                                    verts_primitiva[i],
                                    verts_primitiva[i + 2],
                                )
                            )
                elif tipo_primitiva == 0xA0:
                    for i in range(1, len(verts_primitiva) - 1):
                        triangulos_lista.append(
                            (
                                verts_primitiva[0],
                                verts_primitiva[i],
                                verts_primitiva[i + 1],
                            )
                        )
                caras_por_mat[nombre_mat_unico].extend(triangulos_lista)

        escena_grupos.append((f"MREA{id_archivo}_{idx_malla}", caras_por_mat))
        idx_seccion = idx_primera_sub + cant_submallas

    return True


# FUNCIÓN PRINCIPAL DE PROCESAMIENTO DEL ARCHIVO TXT GUÍA
def procesar_archivo_txt(ruta_txt):
    global search_folder, models_folder, textures_folder_name, nombre_escena_actual

    # Reiniciar variables de estado al iniciar un nuevo archivo TXT
    search_folder = None
    models_folder = None
    textures_folder_name = "TXTR"
    nombre_escena_actual = None
    reiniciar_escena()

    # Cargar todo el contenido del TXT en una lista de líneas y cerrar el archivo
    with open(ruta_txt, "r", encoding="utf-8", errors="replace") as archivo_txt:
        lineas_txt = archivo_txt.readlines()

    # Analizar línea por línea y ejecutar la acción correspondiente
    for linea_raw in lineas_txt:
        linea_val = linea_raw.strip()

        # Ignorar líneas vacías
        if not linea_val:
            continue

        # Actualizar carpeta de búsqueda origen (expandiendo %USERNAME%) e indexar recursivamente
        if linea_val.startswith("Search folder:"):
            ruta_str = resolver_ruta_windows(linea_val.split("Search folder:", 1)[1])
            search_folder = pathlib.Path(ruta_str)
            indexar_carpeta_busqueda(search_folder)
            continue

        # Actualizar carpeta destino de modelos decodificados (expandiendo %USERNAME%)
        if linea_val.startswith("Models folder:"):
            ruta_str = resolver_ruta_windows(linea_val.split("Models folder:", 1)[1])
            models_folder = pathlib.Path(ruta_str)
            continue

        # Actualizar nombre o ruta de carpeta de texturas (expandiendo %USERNAME% y quitando comillas)
        if linea_val.startswith("Textures folder:"):
            textures_folder_name = resolver_ruta_windows(
                linea_val.split("Textures folder:", 1)[1]
            )
            continue

        # Iniciar un nuevo bloque de escena guardando y reportando previamente el anterior
        if linea_val.startswith("Name:"):
            if nombre_escena_actual is not None:
                finalizar_y_reportar_escena()
            reiniciar_escena()
            nombre_escena_actual = linea_val.split("Name:", 1)[1].strip()
            continue

        # Omitir archivos CINF y ANCS sin soporte por ahora
        linea_upper = linea_val.upper()
        if linea_upper.endswith(".CINF") or linea_upper.endswith(".ANCS"):
            continue

        # Buscar y acumular archivos CMDL en la escena actual
        if linea_upper.endswith(".CMDL"):
            try:
                ruta_archivo = buscar_archivo_recursivo(linea_val)
                if (
                    not ruta_archivo
                    or not ruta_archivo.is_file()
                    or not anexar_cmdl_a_escena(ruta_archivo)
                ):
                    escena_archivos_fallidos.append(linea_val)
            except Exception:
                escena_archivos_fallidos.append(linea_val)
            continue

        # Buscar y acumular archivos MREA en la escena actual
        if linea_upper.endswith(".MREA"):
            try:
                ruta_archivo = buscar_archivo_recursivo(linea_val)
                if (
                    not ruta_archivo
                    or not ruta_archivo.is_file()
                    or not anexar_mrea_a_escena(ruta_archivo)
                ):
                    escena_archivos_fallidos.append(linea_val)
            except Exception:
                escena_archivos_fallidos.append(linea_val)
            continue

    # Guardar y reportar la última escena pendiente al terminar de recorrer todas las líneas
    if nombre_escena_actual is not None:
        finalizar_y_reportar_escena()
        reiniciar_escena()

    return True


# PUNTO DE PARTIDA
while True:
    # Solicitar ruta del archivo TXT guía al usuario
    ruta_entrada = resolver_ruta_windows(input("Enter TXT file directory: "))
    ruta_path = pathlib.Path(ruta_entrada)

    # Verificar que la ruta exista y corresponda a un archivo
    if not ruta_path.exists() or not ruta_path.is_file():
        print("Wrong directory\n")
        continue

    # Mostrar separador visual para inicio de resultados
    print("-" * 36)
    try:
        procesar_archivo_txt(ruta_path)
    except Exception:
        print("Processing failed")
    # Mostrar separador final
    print("-" * 36 + "\n")