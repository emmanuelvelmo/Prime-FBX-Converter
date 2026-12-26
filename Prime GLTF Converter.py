import json # Generación del archivo estructural glTF 2.0 con texturas vinculadas
import math # Validación de valores finitos (NaN / inf) para compatibilidad con Godot
import os # Operaciones del sistema de archivos
import pathlib # Manejo moderno de rutas de archivos y directorios
import struct # Interpretación de datos binarios (big-endian, little-endian)
import zlib # Descompresión de chunks Zlib presentes en MREA

import cv2 # Codificación y compresión máxima de texturas PNG
import numpy as np # Construcción rápida de buffers binarios de geometría

# VARIABLES GLOBALES DE ESTADO DEL SCRIPT
search_folder = None # Directorio origen donde buscar archivos CMDL, MREA y TXTR
indice_archivos_busqueda = {} # Diccionario recursivo {nombre_archivo_minuscula: Path}
models_folder = None # Directorio destino donde guardar carpetas con GLTF y BIN
textures_folder_name = "TXTR" # Nombre de subcarpeta (o ruta) destino para las texturas PNG
nombre_escena_actual = None # Nombre del grupo actual indicado por 'Name:'

# VARIABLES GLOBALES DE ACUMULACIÓN DE ESCENA
escena_vertices = [] # Lista global de coordenadas 3D (x, y, z) de la escena actual
escena_uvs = [] # Lista global de coordenadas UV (u, v) de la escena actual
escena_normales = [] # Lista global de vectores normales (nx, ny, nz) de la escena actual
escena_grupos = [] # Lista de bloques geométricos (nombre_grupo, dict_caras_por_mat)
escena_materiales = [] # Lista de diccionarios de propiedades de material de la escena
escena_texturas_uri = {} # Diccionario {clave_hex: uri_png} de texturas procesadas
escena_archivos_fallidos = [] # Lista de nombres de archivos que fallaron en la escena actual

# FUNCIONES DE TEXTURAS (TXTR -> PNG)
# Convierte un color RGB565 a tupla RGBA de 8 bits con alfa opaco
def color_565_a_rgba(color_565):
    rojo_val = ((color_565 >> 11) & 0x1F) * 255 // 31
    verde_val = ((color_565 >> 5) & 0x3F) * 255 // 63
    azul_val = (color_565 & 0x1F) * 255 // 31
    
    return (rojo_val, verde_val, azul_val, 255)

# Convierte un color RGBA5551 o RGBA4444 a tupla RGBA de 8 bits
def color_5a3_a_rgba(color_5a3):
    if color_5a3 & 0x8000:
        rojo_val = ((color_5a3 >> 10) & 0x1F) * 255 // 31
        verde_val = ((color_5a3 >> 5) & 0x1F) * 255 // 31
        azul_val = (color_5a3 & 0x1F) * 255 // 31
        
        return (rojo_val, verde_val, azul_val, 255)
    else:
        alfa_val = ((color_5a3 >> 12) & 0x07) * 255 // 7
        rojo_val = ((color_5a3 >> 8) & 0x0F) * 255 // 15
        verde_val = ((color_5a3 >> 4) & 0x0F) * 255 // 15
        azul_val = (color_5a3 & 0x0F) * 255 // 15
        
        return (rojo_val, verde_val, azul_val, alfa_val)

# Decodifica un bloque DXT1/CMPR de 8 bytes en 16 píxeles RGBA
def decodificar_bloque_cmpr(bloque_datos):
    color_0 = (bloque_datos[0] << 8) | bloque_datos[1]
    color_1 = (bloque_datos[2] << 8) | bloque_datos[3]
    rgb_0 = color_565_a_rgba(color_0)
    rgb_1 = color_565_a_rgba(color_1)
    
    if color_0 > color_1:
        colores_lista = [rgb_0, rgb_1, tuple((2 * rgb_0[i] + rgb_1[i]) // 3 for i in range(3)) + (255,), tuple((rgb_0[i] + 2 * rgb_1[i]) // 3 for i in range(3)) + (255,)]
    else:
        colores_lista = [rgb_0, rgb_1, tuple((rgb_0[i] + rgb_1[i]) // 2 for i in range(3)) + (255,), (0, 0, 0, 0)]
    
    indices_lista = []
    
    for byte_val in bloque_datos[4:8]:
        for bit_pos in range(3, -1, -1):
            indices_lista.append((byte_val >> (bit_pos * 2)) & 0x3)
    
    return [colores_lista[idx] for idx in indices_lista]

# Decodifica un archivo TXTR de Metroid Prime y lo guarda como PNG
def txtr_a_png(ruta_entrada, ruta_salida):
    with open(ruta_entrada, "rb") as archivo_txtr:
        header_val = archivo_txtr.read(12)
        
        if len(header_val) < 12:
            return False
        
        formato_tx, ancho_val, alto_val, _ = struct.unpack(">IHHI", header_val)
        datos_val = archivo_txtr.read()
    
    if ancho_val == 0 or alto_val == 0:
        return False

    pixeles_matriz = np.zeros((alto_val, ancho_val, 4), dtype = np.uint8)
    pixeles_matriz[:, :, 3] = 255
    pos_cursor = 0

    # Formato 0xA: DXT1/CMPR comprimido en bloques de 4x4
    if formato_tx == 0xA:
        for y_val in range(0, alto_val // 4, 2):
            for x_val in range(0, ancho_val // 4, 2):
                for dy_val in range(2):
                    for dx_val in range(2):
                        bloque_val = datos_val[pos_cursor : pos_cursor + 8]
                        pos_cursor += 8
                        
                        if len(bloque_val) < 8:
                            continue
                        
                        pixeles_bloque = decodificar_bloque_cmpr(bloque_val)
                        bx = (x_val + dx_val) * 4
                        by = (y_val + dy_val) * 4
                        
                        for py in range(4):
                            for px in range(4):
                                if by + py < alto_val and bx + px < ancho_val:
                                    pixeles_matriz[by + py, bx + px] = pixeles_bloque[(py * 4) + px]
    # Formato 0x8: RGBA5551 en bloques de 4x4
    elif formato_tx == 0x8:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 2 > len(datos_val):
                            break
                        
                        val_pixel = struct.unpack_from(">H", datos_val, pos_cursor)[0]
                        pos_cursor += 2
                        
                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py, bx + px] = color_5a3_a_rgba(val_pixel)
    # Formato 0x7: RGB565 en bloques de 4x4
    elif formato_tx == 0x7:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 2 > len(datos_val):
                            break
                        
                        val_pixel = struct.unpack_from(">H", datos_val, pos_cursor)[0]
                        pos_cursor += 2
                        
                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py, bx + px] = color_565_a_rgba(val_pixel)
    # Formato 0x9: RGBA8888 en bloques de 4x4 con planos separados
    elif formato_tx == 0x9:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                if pos_cursor + 64 > len(datos_val):
                    break
                
                ar_bloque = datos_val[pos_cursor : pos_cursor + 32]
                gb_bloque = datos_val[pos_cursor + 32 : pos_cursor + 64]
                pos_cursor += 64
                
                for i in range(16):
                    alfa_val = ar_bloque[i * 2]
                    rojo_val = ar_bloque[i * 2 + 1]
                    verde_val = gb_bloque[i * 2]
                    azul_val = gb_bloque[i * 2 + 1]
                    px = bx + (i % 4)
                    py = by + (i // 4)
                    
                    if py < alto_val and px < ancho_val:
                        pixeles_matriz[py, px] = (rojo_val, verde_val, azul_val, alfa_val)
    # Formato 0x5: paleta de 8 bits en bloques de 4x8
    elif formato_tx == 0x5:
        if len(datos_val) < 8:
            return False
        
        pal_fmt, _, pal_cnt = struct.unpack_from(">IHH", datos_val, 0)
        pos_cursor = 8
        paleta_lista = []
        
        for _ in range(pal_cnt):
            val_pal = struct.unpack_from(">H", datos_val, pos_cursor)[0]
            pos_cursor += 2
            paleta_lista.append(color_565_a_rgba(val_pal) if pal_fmt == 1 else color_5a3_a_rgba(val_pal))
        
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break
                        
                        idx_pal = datos_val[pos_cursor]
                        pos_cursor += 1
                        
                        if by + py < alto_val and bx + px < ancho_val and idx_pal < len(paleta_lista):
                            pixeles_matriz[by + py, bx + px] = paleta_lista[idx_pal]
    # Formato 0x4: paleta de 4 bits en bloques de 8x8
    elif formato_tx == 0x4:
        if len(datos_val) < 8:
            return False
        
        pal_fmt, _, pal_cnt = struct.unpack_from(">IHH", datos_val, 0)
        pos_cursor = 8
        paleta_lista = []
        
        for _ in range(pal_cnt):
            val_pal = struct.unpack_from(">H", datos_val, pos_cursor)[0]
            pos_cursor += 2
            paleta_lista.append(color_565_a_rgba(val_pal) if pal_fmt == 1 else color_5a3_a_rgba(val_pal))
        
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
                        
                        if by + py < alto_val and bx + px < ancho_val and i0 < len(paleta_lista):
                            pixeles_matriz[by + py, bx + px] = paleta_lista[i0]
                        
                        if by + py < alto_val and bx + px + 1 < ancho_val and i1 < len(paleta_lista):
                            pixeles_matriz[by + py, bx + px + 1] = paleta_lista[i1]
    # Formato 0x3: escala de grises con alfa de 16 bits en bloques de 4x4
    elif formato_tx == 0x3:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 4):
                for py in range(4):
                    for px in range(4):
                        if pos_cursor + 1 >= len(datos_val):
                            break
                        
                        alfa_val = datos_val[pos_cursor]
                        gris_val = datos_val[pos_cursor + 1]
                        pos_cursor += 2
                        
                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py, bx + px] = (gris_val, gris_val, gris_val, alfa_val)
    # Formato 0x2: escala de grises con alfa de 4 bits en bloques de 4x8
    elif formato_tx == 0x2:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break
                        
                        byte_ia = datos_val[pos_cursor]
                        alfa_val = ((byte_ia >> 4) & 0xF) * 17
                        gris_val = (byte_ia & 0xF) * 17
                        pos_cursor += 1
                        
                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py, bx + px] = (gris_val, gris_val, gris_val, alfa_val)
    # Formato 0x1: escala de grises de 8 bits en bloques de 4x8
    elif formato_tx == 0x1:
        for by in range(0, alto_val, 4):
            for bx in range(0, ancho_val, 8):
                for py in range(4):
                    for px in range(8):
                        if pos_cursor >= len(datos_val):
                            break
                        
                        gris_val = datos_val[pos_cursor]
                        pos_cursor += 1
                        
                        if by + py < alto_val and bx + px < ancho_val:
                            pixeles_matriz[by + py, bx + px] = (gris_val, gris_val, gris_val, 255)
    # Formato 0x0: escala de grises de 4 bits en bloques de 8x8
    elif formato_tx == 0x0:
        for by in range(0, alto_val, 8):
            for bx in range(0, ancho_val, 8):
                for py in range(8):
                    for px in range(0, 8, 2):
                        if pos_cursor >= len(datos_val):
                            break
                        
                        byte_val = datos_val[pos_cursor]
                        pos_cursor += 1
                        
                        for sub_idx, nibble_val in enumerate(((byte_val >> 4) & 0xF, byte_val & 0xF)):
                            gris_val = nibble_val * 17
                            
                            if by + py < alto_val and bx + px + sub_idx < ancho_val:
                                pixeles_matriz[by + py, bx + px + sub_idx] = (gris_val, gris_val, gris_val, 255)
    else:
        return False

    tiene_alfa = bool(np.any(pixeles_matriz[:, :, 3] < 255))
    
    if tiene_alfa:
        img_cv = cv2.cvtColor(pixeles_matriz, cv2.COLOR_RGBA2BGRA)
    else:
        img_cv = cv2.cvtColor(pixeles_matriz[:, :, :3], cv2.COLOR_RGB2BGR)
    
    ok_encode, buffer_png = cv2.imencode(".png", img_cv, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    
    if not ok_encode:
        return False
    
    with open(ruta_salida, "wb") as archivo_png:
        archivo_png.write(buffer_png.tobytes())
    
    return True

# FUNCIONES DE DESCOMPRESIÓN LZO1X / ZLIB (MREA METROID PRIME 2 Y 3)
# Descomprime un bloque LZO1X completo (implementación portada de lzo1x_decompress)
def descomprimir_chunk_lzo1x(src):
    out = bytearray()
    ip = 0
    n = len(src)
    
    if n == 0:
        return bytes(out)
    
    salir_a_match = False
    t = src[ip]
    ip += 1
    
    if t > 17:
        t -= 17
        out.extend(src[ip : ip + t])
        ip += t
        
        if t < 4:
            t = src[ip]
            ip += 1
            salir_a_match = True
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
                    salir_a_match = True
            else:
                salir_a_match = True
    
    eof_alcanzado = False
    
    while ip < n and not eof_alcanzado:
        if not salir_a_match:
            if t == -1:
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
                    else:
                        t = -1
                        
                        continue
        
        salir_a_match = False
        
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

# Descomprime un bloque MP2/MP3 completo dividido en chunks de hasta 0x4000 bytes (LZO1X o Zlib)
def descomprimir_bloque_mp2(flujo_bloque, tam_descomp_esperado):
    salida = bytearray()
    pos = 0
    limite = len(flujo_bloque)

    # Procesar cada chunk del bloque comprimido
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
        elif len(datos_chunk) >= 2 and datos_chunk[0] == 0x78 and datos_chunk[1] in (0x01, 0x5E, 0x9C, 0xDA):
            salida.extend(zlib.decompress(datos_chunk))
        else:
            try:
                salida.extend(descomprimir_chunk_lzo1x(datos_chunk))
            except IndexError:
                # Respaldo con zlib raw deflate si no es LZO1X estándar
                salida.extend(zlib.decompress(datos_chunk, -15))
    
    return bytes(salida[:tam_descomp_esperado])

# FUNCIONES AUXILIARES DE BÚSQUEDA RECURSIVA, GESTIÓN DE ESCENA Y RUTAS
# Limpia comillas y expande variables de entorno en una ruta de Windows
def resolver_ruta_windows(texto_ruta):
    ruta_limpia = texto_ruta.strip().strip('"')
    
    return os.path.expandvars(ruta_limpia)

# Indexa recursivamente todos los archivos de una carpeta raíz en un diccionario
def indexar_carpeta_busqueda(carpeta_raiz):
    global indice_archivos_busqueda
    
    indice_archivos_busqueda = {}
    
    if carpeta_raiz is None or not carpeta_raiz.is_dir():
        return
    
    for dir_actual, subdirs, archivos in os.walk(carpeta_raiz):
        subdirs.sort()
        archivos.sort()
        ruta_dir = pathlib.Path(dir_actual)
        
        for nombre_archivo in archivos:
            clave_lower = nombre_archivo.lower()
            
            if clave_lower not in indice_archivos_busqueda:
                indice_archivos_busqueda[clave_lower] = ruta_dir / nombre_archivo

# Busca un archivo por nombre en el índice recursivo (sin distinguir mayúsculas)
def buscar_archivo_recursivo(nombre_archivo):
    if not indice_archivos_busqueda:
        return None
    
    return indice_archivos_busqueda.get(nombre_archivo.lower(), None)

# Reinicia todas las listas globales de acumulación de la escena actual
def reiniciar_escena():
    global escena_vertices, escena_uvs, escena_normales, escena_grupos
    global escena_materiales, escena_texturas_uri, escena_archivos_fallidos
    
    escena_vertices = []
    escena_uvs = []
    escena_normales = []
    escena_grupos = []
    escena_materiales = []
    escena_texturas_uri = {}
    escena_archivos_fallidos = []

# Reemplaza caracteres inválidos de nombre de archivo por guiones bajos
def sanitizar_nombre(nombre_raw):
    caracteres_invalidos = r'<>:"/|?*'
    nombre_limpio = "".join("_" if c in caracteres_invalidos else c for c in nombre_raw)
    
    return nombre_limpio.strip()

# Calcula la ruta de salida de texturas y el prefijo URI para el glTF
def obtener_destino_texturas(dir_salida_gltf):
    tex_path = pathlib.Path(textures_folder_name)
    
    if tex_path.is_absolute():
        dir_salida_tex = tex_path / dir_salida_gltf.name
        uri_prefijo = dir_salida_tex.resolve().as_uri()
    else:
        dir_salida_tex = dir_salida_gltf / tex_path
        uri_prefijo = tex_path.as_posix()
    
    return dir_salida_tex, uri_prefijo

# Busca, decodifica y registra una textura TXTR para la escena actual
def procesar_textura_escena(nombre_hex, dir_salida_gltf):
    if not nombre_hex:
        return None
    
    clave_hex = nombre_hex.lower()
    
    if clave_hex in escena_texturas_uri:
        return clave_hex
    
    archivo_txtr = buscar_archivo_recursivo(f"{clave_hex}.txtr")
    
    if not archivo_txtr or not archivo_txtr.is_file():
        return None
    
    dir_salida_tex, uri_prefijo = obtener_destino_texturas(dir_salida_gltf)
    dir_salida_tex.mkdir(parents = True, exist_ok = True)
    nombre_png = f"{clave_hex}.png"
    ruta_png = dir_salida_tex / nombre_png
    
    if not ruta_png.is_file():
        if not txtr_a_png(archivo_txtr, ruta_png):
            return None
    
    escena_texturas_uri[clave_hex] = f"{uri_prefijo}/{nombre_png}"
    
    return clave_hex

# Escribe los archivos GLTF y BIN de la escena actual y reporta el resultado
def finalizar_y_reportar_escena():
    if not nombre_escena_actual:
        return
    
    guardado_ok = False
    
    if models_folder is not None and textures_folder_name and escena_vertices and escena_grupos:
        nombre_limpio = sanitizar_nombre(nombre_escena_actual)
        dir_salida_gltf = models_folder / nombre_limpio
        dir_salida_gltf.mkdir(parents = True, exist_ok = True)
        nombre_bin = f"{nombre_limpio}.bin"
        ruta_gltf = dir_salida_gltf / f"{nombre_limpio}.gltf"
        ruta_bin = dir_salida_gltf / nombre_bin
        gltf = {"asset": {"version": "2.0", "generator": "Metroid Prime GLTF Converter"}, "scene": 0, "scenes": [{"name": nombre_limpio, "nodes": []}], "nodes": [], "meshes": [], "materials": [], "textures": [], "images": [], "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}], "buffers": [], "bufferViews": [], "accessors": []}
        bin_buffer = bytearray()

        # Agrega un bufferView al glTF con alineación de 4 bytes
        def agregar_buffer_view(datos_bytes, target = None):
            while len(bin_buffer) % 4 != 0:
                bin_buffer.append(0x00)
            
            byte_offset = len(bin_buffer)
            bin_buffer.extend(datos_bytes)
            bv = {"buffer": 0, "byteOffset": byte_offset, "byteLength": len(datos_bytes)}
            
            if target is not None:
                bv["target"] = target
            
            gltf["bufferViews"].append(bv)
            
            return len(gltf["bufferViews"]) - 1

        # Agrega un accessor al glTF con metadatos opcionales de min/max
        def agregar_accessor(bv_idx, component_type, count, acc_type, min_vals = None, max_vals = None):
            acc = {"bufferView": bv_idx, "byteOffset": 0, "componentType": component_type, "count": count, "type": acc_type}
            
            if min_vals is not None:
                acc["min"] = min_vals
            
            if max_vals is not None:
                acc["max"] = max_vals
            
            gltf["accessors"].append(acc)
            
            return len(gltf["accessors"]) - 1

        # Construir tablas de texturas y materiales del glTF
        mapa_tex_gltf = {}
        
        for clave_hex, uri_png in escena_texturas_uri.items():
            img_idx = len(gltf["images"])
            gltf["images"].append({"name": clave_hex, "uri": uri_png})
            tex_idx = len(gltf["textures"])
            gltf["textures"].append({"sampler": 0, "source": img_idx})
            mapa_tex_gltf[clave_hex] = tex_idx
        
        mapa_mat_gltf = {}
        
        for mat_info in escena_materiales:
            nombre_mat = mat_info["nombre"]
            
            if nombre_mat in mapa_mat_gltf:
                continue
            
            pbr = {"baseColorFactor": [1.0, 1.0, 1.0, 1.0], "metallicFactor": mat_info.get("metallic", 0.0), "roughnessFactor": mat_info.get("roughness", 0.85)}
            
            tex_dif = mat_info.get("tex_dif")
            
            if tex_dif and tex_dif in mapa_tex_gltf:
                pbr["baseColorTexture"] = {"index": mapa_tex_gltf[tex_dif]}
            
            mat_gltf = {"name": nombre_mat, "pbrMetallicRoughness": pbr, "doubleSided": mat_info.get("double_sided", False)}
            alpha_mode = mat_info.get("alpha_mode", "OPAQUE")
            
            if alpha_mode != "OPAQUE":
                mat_gltf["alphaMode"] = alpha_mode
            
            if alpha_mode == "MASK":
                mat_gltf["alphaCutoff"] = 0.5
            
            tex_emissive = mat_info.get("tex_emissive")
            
            if tex_emissive and tex_emissive in mapa_tex_gltf:
                mat_gltf["emissiveTexture"] = {"index": mapa_tex_gltf[tex_emissive]}
                mat_gltf["emissiveFactor"] = [1.0, 1.0, 1.0]
            
            tex_occ = mat_info.get("tex_occ")
            
            if tex_occ and tex_occ in mapa_tex_gltf:
                mat_gltf["occlusionTexture"] = {"index": mapa_tex_gltf[tex_occ], "strength": 0.65}
            
            mapa_mat_gltf[nombre_mat] = len(gltf["materials"])
            gltf["materials"].append(mat_gltf)

        # Obtiene el índice glTF de un material o crea uno por defecto si no existe
        def obtener_indice_material(nombre_mat):
            if nombre_mat in mapa_mat_gltf:
                return mapa_mat_gltf[nombre_mat]
            
            idx_fallback = len(gltf["materials"])
            gltf["materials"].append({"name": nombre_mat, "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 0.85}})
            mapa_mat_gltf[nombre_mat] = idx_fallback
            
            return idx_fallback

        max_v = len(escena_vertices)
        max_vt = len(escena_uvs)
        max_vn = len(escena_normales)

        # Construir meshes y nodos para cada grupo de la escena
        for nombre_grupo, caras_por_mat in escena_grupos:
            primitivas_gltf = []
            
            for nombre_mat, lista_tris in caras_por_mat.items():
                if not lista_tris:
                    continue
                
                mapa_vertices_unicos = {}
                pos_list = []
                norm_list = []
                uv_list = []
                indices_list = []
                tiene_normales = False
                tiene_uvs = False
                
                for v1, v2, v3 in lista_tris:
                    if v1[0] == v2[0] or v2[0] == v3[0] or v1[0] == v3[0]:
                        continue
                    
                    if not (1 <= v1[0] <= max_v and 1 <= v2[0] <= max_v and 1 <= v3[0] <= max_v):
                        continue
                    
                    tri_indices = []
                    
                    for v_i, t_i, n_i in (v1, v2, v3):
                        t_ok = t_i if (t_i is not None and 1 <= t_i <= max_vt) else None
                        n_ok = n_i if (n_i is not None and 1 <= n_i <= max_vn) else None
                        clave_vert = (v_i, t_ok, n_ok)
                        idx_unico = mapa_vertices_unicos.get(clave_vert)
                        
                        if idx_unico is None:
                            idx_unico = len(pos_list)
                            mapa_vertices_unicos[clave_vert] = idx_unico
                            vx, vy, vz = escena_vertices[v_i - 1]
                            pos_list.append((vx if math.isfinite(vx) else 0.0, vy if math.isfinite(vy) else 0.0, vz if math.isfinite(vz) else 0.0))
                            
                            if n_ok is not None:
                                tiene_normales = True
                                nx, ny, nz = escena_normales[n_ok - 1]
                                nx_ok = nx if math.isfinite(nx) else 0.0
                                ny_ok = ny if math.isfinite(ny) else 1.0
                                nz_ok = nz if math.isfinite(nz) else 0.0
                                norm_list.append((nx_ok, ny_ok, nz_ok))
                            else:
                                norm_list.append((0.0, 1.0, 0.0))
                            
                            if t_ok is not None:
                                tiene_uvs = True
                                u_val, v_val = escena_uvs[t_ok - 1]
                                u_ok = u_val if math.isfinite(u_val) else 0.0
                                v_ok = v_val if math.isfinite(v_val) else 0.0
                                uv_list.append((u_ok, 1.0 - v_ok))
                            else:
                                uv_list.append((0.0, 0.0))
                        
                        tri_indices.append(idx_unico)
                    
                    indices_list.extend(tri_indices)
                
                if not indices_list or not pos_list:
                    continue
                
                arr_pos = np.array(pos_list, dtype = np.float32)
                min_pos = [float(x) for x in arr_pos.min(axis = 0)]
                max_pos = [float(x) for x in arr_pos.max(axis = 0)]
                bv_pos = agregar_buffer_view(arr_pos.tobytes(), target = 34962)
                acc_pos = agregar_accessor(bv_pos, 5126, len(pos_list), "VEC3", min_pos, max_pos)
                atributos_prim = {"POSITION": acc_pos}
                
                if tiene_normales:
                    arr_norm = np.array(norm_list, dtype = np.float32)
                    bv_norm = agregar_buffer_view(arr_norm.tobytes(), target = 34962)
                    acc_norm = agregar_accessor(bv_norm, 5126, len(norm_list), "VEC3")
                    atributos_prim["NORMAL"] = acc_norm
                
                if tiene_uvs:
                    arr_uv = np.array(uv_list, dtype = np.float32)
                    bv_uv = agregar_buffer_view(arr_uv.tobytes(), target = 34962)
                    acc_uv = agregar_accessor(bv_uv, 5126, len(uv_list), "VEC2")
                    atributos_prim["TEXCOORD_0"] = acc_uv
                
                arr_idx = np.array(indices_list, dtype = np.uint32)
                bv_idx = agregar_buffer_view(arr_idx.tobytes(), target = 34963)
                acc_idx = agregar_accessor(bv_idx, 5125, len(indices_list), "SCALAR")
                primitivas_gltf.append({"attributes": atributos_prim, "indices": acc_idx, "material": obtener_indice_material(nombre_mat), "mode": 4})
            if primitivas_gltf:
                mesh_idx = len(gltf["meshes"])
                gltf["meshes"].append({"name": nombre_grupo, "primitives": primitivas_gltf})
                node_idx = len(gltf["nodes"])
                gltf["nodes"].append({"name": nombre_grupo, "mesh": mesh_idx})
                gltf["scenes"][0]["nodes"].append(node_idx)

        # Escribir archivos GLTF y BIN si se generó al menos un mesh
        if gltf["meshes"]:
            if not gltf["textures"]:
                del gltf["textures"]
                del gltf["images"]
                del gltf["samplers"]
            
            if not gltf["materials"]:
                del gltf["materials"]
            
            while len(bin_buffer) % 4 != 0:
                bin_buffer.append(0x00)
            
            gltf["buffers"].append({"uri": nombre_bin, "byteLength": len(bin_buffer)})
            
            with open(ruta_bin, "wb") as archivo_bin:
                archivo_bin.write(bin_buffer)
            
            with open(ruta_gltf, "w", encoding = "utf-8") as archivo_gltf:
                json.dump(gltf, archivo_gltf, indent = 2)
            
            guardado_ok = True
    
    if guardado_ok and not escena_archivos_fallidos:
        print(f"{nombre_escena_actual} -> processed", flush = True)
    else:
        if escena_archivos_fallidos:
            lista_fallos = ", ".join(escena_archivos_fallidos)
            print(f"{nombre_escena_actual} -> FAILED ({lista_fallos})", flush = True)
        else:
            print(f"{nombre_escena_actual} -> FAILED", flush = True)

# FUNCIONES DE DECODIFICACIÓN CMDL (PRIME 1, 2 Y 3)
# Recorta el padding final de una sección para que su longitud sea múltiplo del tamaño de elemento
def limpiar_padding_seccion(datos_seccion, tamano_elemento):
    if tamano_elemento <= 0:
        return datos_seccion
    
    longitud_valida = (len(datos_seccion) // tamano_elemento) * tamano_elemento
    
    return datos_seccion[:longitud_valida]

# Extrae atributos de vértice, detección de lightmap e índices de textura de un bloque de material MP1/MP2
def parsear_atributos_material(mat_datos, offset_val):
    flags_mat, cant_tex = struct.unpack_from(">II", mat_datos, offset_val)
    indices_tex = struct.unpack_from(f">{cant_tex}I", mat_datos, offset_val + 8)
    pos_cursor = offset_val + 8 + (cant_tex * 4)
    atributos_vtx = struct.unpack_from(">I", mat_datos, pos_cursor)[0]
    usa_lightmap = bool(flags_mat & 0x00020000) and (cant_tex > 1)
    
    return usa_lightmap, atributos_vtx, indices_tex, flags_mat

# Calcula el stride de un vértice y los offsets de sus atributos (MP1/MP2)
def obtener_stride_y_offsets(atributos_vtx, usa_lightmap):
    offset_bytes = 0
    offsets_dict = {"pos": None, "norm": None, "uv_dif": None}
    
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
    
    uv_objetivo = 1 if usa_lightmap else 0
    
    for uv_idx in range(8):
        tipo_uv = (atributos_vtx >> (8 + uv_idx * 2)) & 0x0003
        
        if tipo_uv:
            if uv_idx == uv_objetivo:
                offsets_dict["uv_dif"] = offset_bytes
            
            offset_bytes += 2 if tipo_uv == 3 else 1
    
    return offset_bytes, offsets_dict

# Parsea un bloque de material MP3 con etiquetas PASS/INT/END y extrae propiedades PBR
def parsear_material_mp3(mat_datos, offset_val, fin_mat):
    flags_mat = struct.unpack_from(">I", mat_datos, offset_val)[0]
    atributos_vtx = struct.unpack_from(">I", mat_datos, offset_val + 12)[0]
    pos_cursor = offset_val + 28
    id_tex_principal = None
    id_tex_respaldo = None
    id_tex_emissive = None
    tiene_reflejo = False
    
    while pos_cursor + 8 <= fin_mat:
        etiqueta_bloque = mat_datos[pos_cursor : pos_cursor + 4]
        pos_cursor += 4
        
        if etiqueta_bloque == b"END ":
            break
        elif etiqueta_bloque == b"PASS":
            tamano_pass = struct.unpack_from(">I", mat_datos, pos_cursor)[0]
            sub_tipo = mat_datos[pos_cursor + 4 : pos_cursor + 8]
            
            if tamano_pass >= 16 and (pos_cursor + 12) <= fin_mat:
                id_tex_64 = struct.unpack_from(">Q", mat_datos, pos_cursor + 12)[0]
                hex_str = f"{id_tex_64:016x}"
                
                if id_tex_64 != 0 and id_tex_64 != 0xFFFFFFFFFFFFFFFF:
                    if sub_tipo in (b"CLR ", b"DIFF") and id_tex_principal is None:
                        id_tex_principal = hex_str
                    elif sub_tipo in (b"INCA", b"GLOW") and id_tex_emissive is None:
                        id_tex_emissive = hex_str
                    elif sub_tipo in (b"SPEC", b"RFLV", b"REFL"):
                        tiene_reflejo = True
                        
                        if id_tex_respaldo is None:
                            id_tex_respaldo = hex_str
                    elif id_tex_respaldo is None:
                        id_tex_respaldo = hex_str
            
            pos_cursor += 4 + tamano_pass
        elif etiqueta_bloque == b"INT ":
            tamano_int = struct.unpack_from(">I", mat_datos, pos_cursor + 4)[0]
            pos_cursor += 8 + tamano_int
        else:
            break
    
    tex_dif = id_tex_principal if id_tex_principal else id_tex_respaldo
    props_extra = {"tex_dif": tex_dif, "tex_emissive": id_tex_emissive, "tex_occ": None, "metallic": 0.45 if tiene_reflejo else 0.0, "roughness": 0.35 if tiene_reflejo else 0.85, "alpha_mode": "BLEND" if (flags_mat & 0x00000030) else "OPAQUE", "double_sided": bool(flags_mat & 0x00000004)}
    
    return atributos_vtx, props_extra

# Calcula el stride de un vértice y los offsets de sus atributos (MP3)
def obtener_stride_y_offsets_mp3(atributos_vtx):
    offset_bytes = 0
    offsets_dict = {"pos": None, "norm": None, "uv_dif": None}
    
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
        offsets_dict["col0"] = offset_bytes
        offset_bytes += 2 if tipo_col_0 == 3 else 1
    
    tipo_col_1 = (atributos_vtx >> 6) & 0x0003
    
    if tipo_col_1:
        offset_bytes += 2 if tipo_col_1 == 3 else 1
    
    for uv_idx in range(8):
        tipo_uv = (atributos_vtx >> (8 + uv_idx * 2)) & 0x0003
        
        if tipo_uv:
            if uv_idx == 0:
                offsets_dict["uv_dif"] = offset_bytes
            
            offset_bytes += 2 if tipo_uv == 3 else 1
    
    return offset_bytes, offsets_dict

# Construye propiedades PBR de un material MP1/MP2 a partir de sus flags e índices de textura
def construir_props_material_mp12(flags_mat, usa_lm, indices_t, hex_tex_local, dir_salida_gltf):
    idx_capa_dif = 1 if usa_lm else 0
    hex_dif = hex_tex_local.get(indices_t[idx_capa_dif]) if len(indices_t) > idx_capa_dif else None
    
    if hex_dif is None and len(indices_t) > 0:
        hex_dif = hex_tex_local.get(indices_t[0])
    
    hex_occ = hex_tex_local.get(indices_t[0]) if (usa_lm and len(indices_t) > 0) else None
    hex_emissive = None
    idx_extra = 2 if usa_lm else 1
    tiene_capa_extra = len(indices_t) > idx_extra
    
    if tiene_capa_extra and (flags_mat & 0x00000008):
        hex_emissive = hex_tex_local.get(indices_t[idx_extra])
    
    if flags_mat & 0x00000020:
        alpha_mode = "MASK"
    elif flags_mat & 0x00000010:
        alpha_mode = "BLEND"
    else:
        alpha_mode = "OPAQUE"
    
    tiene_reflejo = tiene_capa_extra and hex_emissive is None
    
    return {"tex_dif": procesar_textura_escena(hex_dif, dir_salida_gltf) if hex_dif else None, "tex_emissive": procesar_textura_escena(hex_emissive, dir_salida_gltf) if hex_emissive else None, "tex_occ": procesar_textura_escena(hex_occ, dir_salida_gltf) if hex_occ else None, "metallic": 0.40 if tiene_reflejo else 0.0, "roughness": 0.35 if tiene_reflejo else 0.85, "alpha_mode": alpha_mode, "double_sided": bool(flags_mat & 0x00000004)}

# Decodifica un archivo CMDL completo y anexa su geometría a la escena actual
def anexar_cmdl_a_escena(ruta_cmdl):
    if not nombre_escena_actual or models_folder is None or not textures_folder_name:
        return False
    
    with open(ruta_cmdl, "rb") as archivo_cmdl:
        datos_binarios = archivo_cmdl.read()
    
    if len(datos_binarios) < 0x2C:
        return False
    
    magic_num, version_cmdl, flags_cmdl = struct.unpack_from(">III", datos_binarios, 0x00)
    
    if magic_num != 0xDEADBABE:
        return False
    
    cant_secciones, cant_mat_sets = struct.unpack_from(">II", datos_binarios, 0x24)
    
    if len(datos_binarios) < 0x2C + (cant_secciones * 4):
        return False
    
    tamanos_secciones = struct.unpack_from(f">{cant_secciones}I", datos_binarios, 0x2C)
    fin_cabecera = 0x2C + (cant_secciones * 4)
    offset_actual = (fin_cabecera + 31) & ~31
    secciones_crudas = []

    # Extraer todas las secciones del archivo CMDL
    for tamano_sec in tamanos_secciones:
        secciones_crudas.append(datos_binarios[offset_actual : offset_actual + tamano_sec])
        offset_actual += tamano_sec
    
    base_geo = 1 if version_cmdl >= 5 else cant_mat_sets
    indice_offsets_sup = (base_geo + 4) if version_cmdl >= 5 else (base_geo + 5)
    
    if len(secciones_crudas) <= indice_offsets_sup:
        return False
    
    sec_materiales = secciones_crudas[0]
    sec_vertices = limpiar_padding_seccion(secciones_crudas[base_geo], 12)
    es_norm_comprimida = bool(flags_cmdl & 0x2) or (version_cmdl == 4)
    tamano_normal = 6 if es_norm_comprimida else 12
    sec_normales = limpiar_padding_seccion(secciones_crudas[base_geo + 1], tamano_normal)
    sec_uv_float = limpiar_padding_seccion(secciones_crudas[base_geo + 3], 8)
    sec_offsets_sup = secciones_crudas[indice_offsets_sup]
    
    if len(sec_offsets_sup) < 4:
        return False
    
    cant_superficies = struct.unpack_from(">I", sec_offsets_sup, 0)[0]
    indice_primera_sup = indice_offsets_sup + 1
    
    if cant_superficies == 0 or len(secciones_crudas) < indice_primera_sup + cant_superficies:
        return False
    
    secciones_superficies = [secciones_crudas[indice_primera_sup + sup_idx] for sup_idx in range(cant_superficies)]
    nombre_limpio = sanitizar_nombre(nombre_escena_actual)
    dir_salida_gltf = models_folder / nombre_limpio
    id_archivo = ruta_cmdl.stem
    offset_v = len(escena_vertices)
    offset_vt = len(escena_uvs)
    offset_vn = len(escena_normales)
    atributos_mat = []
    nombres_mat_local = {}

    # Parsear materiales según versión del CMDL
    if version_cmdl >= 5:
        cant_mat = struct.unpack_from(">I", sec_materiales, 0x00)[0]
        cursor_mat = 4
        
        for idx_mat in range(cant_mat):
            if cursor_mat + 4 > len(sec_materiales):
                break
            
            tamano_mat = struct.unpack_from(">I", sec_materiales, cursor_mat)[0]
            cursor_mat += 4
            fin_bloque_mat = cursor_mat + tamano_mat
            atrib_vtx, props_mp3 = parsear_material_mp3(sec_materiales, cursor_mat, fin_bloque_mat)
            atributos_mat.append((False, atrib_vtx))
            props_mp3["tex_dif"] = procesar_textura_escena(props_mp3["tex_dif"], dir_salida_gltf)
            props_mp3["tex_emissive"] = procesar_textura_escena(props_mp3["tex_emissive"], dir_salida_gltf)
            nombre_mat_unico = f"Mat_{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            props_mp3["nombre"] = nombre_mat_unico
            escena_materiales.append(props_mp3)
            cursor_mat = fin_bloque_mat
    else:
        cant_tex = struct.unpack_from(">I", sec_materiales, 0x00)[0]
        ids_tex = struct.unpack_from(f">{cant_tex}I", sec_materiales, 0x04)
        hex_tex_local = {idx_tex: f"{id_tex:08x}" for idx_tex, id_tex in enumerate(ids_tex)}
        pos_tabla_mat = 4 + (cant_tex * 4)
        cant_mat = struct.unpack_from(">I", sec_materiales, pos_tabla_mat)[0]
        offsets_fin_mat = struct.unpack_from(f">{cant_mat}I", sec_materiales, pos_tabla_mat + 4)
        cursor_mat = pos_tabla_mat + 4 + (cant_mat * 4)
        offset_base_mat = cursor_mat
        
        for idx_mat, offset_fin in enumerate(offsets_fin_mat):
            usa_lm, atrib_vtx, indices_t, flags_mat = parsear_atributos_material(sec_materiales, cursor_mat)
            atributos_mat.append((usa_lm, atrib_vtx))
            props_mat = construir_props_material_mp12(flags_mat, usa_lm, indices_t, hex_tex_local, dir_salida_gltf)
            nombre_mat_unico = f"Mat{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            props_mat["nombre"] = nombre_mat_unico
            escena_materiales.append(props_mat)
            cursor_mat = offset_base_mat + offset_fin

    # Rotación Z-up -> Y-up estándar
    cant_vtx_local = len(sec_vertices) // 12
    verts_local = [(x, z, -y) for x, y, z in (struct.unpack_from(">fff", sec_vertices, i * 12) for i in range(cant_vtx_local))]
    escena_vertices.extend(verts_local)
    norms_local = []
    
    if es_norm_comprimida:
        for i in range(len(sec_normales) // 6):
            nx, ny, nz = struct.unpack_from(">hhh", sec_normales, i * 6)
            norms_local.append((nx / 32768.0, nz / 32768.0, -(ny / 32768.0)))
    else:
        norms_local = [(nx, nz, -ny) for nx, ny, nz in (struct.unpack_from(">fff", sec_normales, i * 12) for i in range(len(sec_normales) // 12))]
    
    escena_normales.extend(norms_local)
    cant_norm_local = len(norms_local)
    uvs_local = []
    
    for i in range(len(sec_uv_float) // 8):
        u_val, v_val = struct.unpack_from(">ff", sec_uv_float, i * 8)
        uvs_local.append((u_val, 1.0 - v_val))
    
    escena_uvs.extend(uvs_local)
    cant_uv_local = len(uvs_local)
    caras_por_mat = {}
    inicio_dl = 0x40 if version_cmdl >= 5 else (((0x2C if version_cmdl == 2 else 0x30) + 31) & ~31)

    # Decodificar cada superficie y extraer primitivas de triángulos
    for sec_sup in secciones_superficies:
        if len(sec_sup) < inicio_dl:
            continue
        
        idx_mat = struct.unpack_from(">I", sec_sup, 0x0C)[0]
        nombre_mat_unico = nombres_mat_local.get(idx_mat, f"Mat{id_archivo}{idx_mat}")
        
        if nombre_mat_unico not in caras_por_mat:
            caras_por_mat[nombre_mat_unico] = []
        
        usa_lm, vtx_attr = atributos_mat[idx_mat] if idx_mat < len(atributos_mat) else (False, 0x030F if version_cmdl >= 5 else 0x000F)
        stride_val, offsets_attr = obtener_stride_y_offsets_mp3(vtx_attr) if version_cmdl >= 5 else obtener_stride_y_offsets(vtx_attr, usa_lm)
        
        if stride_val == 0 or offsets_attr["pos"] is None:
            continue
        
        pos_dl = inicio_dl
        fin_dl = len(sec_sup)

        # Procesar cada primitiva GX dentro de la superficie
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

            # Leer cada vértice de la primitiva con sus índices
            for _ in range(cant_verts):
                if pos_dl + stride_val > fin_dl:
                    break
                
                raw_v = struct.unpack_from(">H", sec_sup, pos_dl + offsets_attr["pos"])[0]
                
                if raw_v >= cant_vtx_local:
                    pos_dl = fin_dl
                    verts_primitiva = []
                    break
                
                v_idx = raw_v + 1 + offset_v
                n_idx = None
                
                if offsets_attr["norm"] is not None and cant_norm_local > 0:
                    raw_n = struct.unpack_from(">H", sec_sup, pos_dl + offsets_attr["norm"])[0]
                    if raw_n < cant_norm_local:
                        n_idx = raw_n + 1 + offset_vn
                
                t_idx = None
                
                if offsets_attr["uv_dif"] is not None and cant_uv_local > 0:
                    raw_t = struct.unpack_from(">H", sec_sup, pos_dl + offsets_attr["uv_dif"])[0]
                    
                    if raw_t < cant_uv_local:
                        t_idx = raw_t + 1 + offset_vt
                
                verts_primitiva.append((v_idx, t_idx, n_idx))
                pos_dl += stride_val
            
            triangulos_lista = []
            
            if tipo_primitiva == 0x90:
                for i in range(0, len(verts_primitiva) - 2, 3):
                    triangulos_lista.append((verts_primitiva[i], verts_primitiva[i + 1], verts_primitiva[i + 2]))
            elif tipo_primitiva == 0x98:
                for i in range(len(verts_primitiva) - 2):
                    if i % 2 == 0:
                        triangulos_lista.append((verts_primitiva[i], verts_primitiva[i + 1], verts_primitiva[i + 2]))
                    else:
                        triangulos_lista.append((verts_primitiva[i + 1], verts_primitiva[i], verts_primitiva[i + 2]))
            elif tipo_primitiva == 0xA0:
                for i in range(1, len(verts_primitiva) - 1):
                    triangulos_lista.append((verts_primitiva[0], verts_primitiva[i], verts_primitiva[i + 1]))
            
            caras_por_mat[nombre_mat_unico].extend(triangulos_lista)
    
    escena_grupos.append((f"CMDL{id_archivo}", caras_por_mat))
    
    return True

# FUNCIONES DE DECODIFICACIÓN MREA (PRIME 1, 2 Y 3)
# Calcula el stride y offsets de un vértice MREA considerando lightmap y versión MP3
def obtener_stride_y_offsets_mrea(atributos_vtx, usa_lightmap, es_mp3):
    offset_bytes = 0
    offsets_dict = {"pos": None, "norm": None, "uv_dif": None}
    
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

# Parsea un bloque de material MREA (MP1/MP2) extrayendo flags y atributos
def parsear_material_mrea(mat_datos, offset_val, es_mp2):
    flags_mat, cant_tex = struct.unpack_from(">II", mat_datos, offset_val)
    indices_tex = struct.unpack_from(f">{cant_tex}I", mat_datos, offset_val + 8)
    pos_cursor = offset_val + 8 + (cant_tex * 4)
    atributos_vtx = struct.unpack_from(">I", mat_datos, pos_cursor)[0]
    
    if es_mp2:
        usa_lightmap = bool(flags_mat & 0x00020000) and (cant_tex > 1)
    else:
        usa_lightmap = bool(flags_mat & 0x6000)
    
    return usa_lightmap, atributos_vtx, indices_tex, flags_mat

# Decodifica un archivo MREA completo y anexa su geometría a la escena actual
def anexar_mrea_a_escena(ruta_mrea):
    if not nombre_escena_actual or models_folder is None or not textures_folder_name:
        return False
    
    with open(ruta_mrea, "rb") as archivo_mrea:
        datos_binarios = archivo_mrea.read()
    
    if len(datos_binarios) < 0x60:
        return False
    
    magic_num, version_mrea = struct.unpack_from(">II", datos_binarios, 0x00)
    
    if magic_num != 0xDEADBEEF or version_mrea not in (15, 21, 25, 30):
        return False
    
    es_mp1 = version_mrea == 15
    es_mp2 = version_mrea in (21, 25)
    es_mp3 = version_mrea >= 30
    cant_mallas, cant_secciones = struct.unpack_from(">II", datos_binarios, 0x38)
    secciones_mrea = []

    # Extraer secciones según versión (MP2 v25 usa bloques LZO comprimidos)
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
        
        tamanos_secciones = struct.unpack_from(f">{cant_secciones}I", datos_binarios, offset_tamanos)
        bloques_info = []
        
        for b in range(cant_bloques):
            u0_buf, u1_descomp, u2_comp, u3_secs = struct.unpack_from(">IIII", datos_binarios, offset_bloques + b * 16)
            bloques_info.append((u0_buf, u1_descomp, u2_comp, u3_secs))
        
        cursor_datos = (fin_cabecera + 31) & ~31
        buffer_descomprimido = bytearray()

        # Descomprimir cada bloque del archivo MREA v25
        for u0_buf, u1_descomp, u2_comp, _ in bloques_info:
            if u1_descomp == 0:
                continue
            
            if u2_comp == 0 or u2_comp == u1_descomp:
                buffer_descomprimido.extend(datos_binarios[cursor_datos : cursor_datos + u1_descomp])
                cursor_datos += (u1_descomp + 31) & ~31
            else:
                pad_inicio = (32 - (u2_comp % 32)) % 32
                flujo_lzo = datos_binarios[cursor_datos + pad_inicio : cursor_datos + pad_inicio + u2_comp]
                cursor_datos += (u2_comp + 31) & ~31
                descomp = descomprimir_bloque_mp2(flujo_lzo, u1_descomp)
                buffer_descomprimido.extend(descomp)
        
        pos_sec = 0
        
        for tamano_sec in tamanos_secciones:
            secciones_mrea.append(bytes(buffer_descomprimido[pos_sec : pos_sec + tamano_sec]))
            pos_sec += tamano_sec
    else:
        offset_tamanos = 0x60 if es_mp1 else (0x64 if version_mrea == 21 else 0x44)
        
        if len(datos_binarios) < offset_tamanos + (cant_secciones * 4):
            return False
        
        tamanos_secciones = struct.unpack_from(f">{cant_secciones}I", datos_binarios, offset_tamanos)
        fin_cabecera = offset_tamanos + (cant_secciones * 4)
        offset_actual = (fin_cabecera + 31) & ~31
        
        for tamano_sec in tamanos_secciones:
            secciones_mrea.append(datos_binarios[offset_actual : offset_actual + tamano_sec])
            offset_actual += tamano_sec
    
    if not secciones_mrea:
        return False

    nombre_limpio = sanitizar_nombre(nombre_escena_actual)
    dir_salida_gltf = models_folder / nombre_limpio
    id_archivo = ruta_mrea.stem
    sec_mat = secciones_mrea[0]
    config_materiales = []
    nombres_mat_local = {}

    # Parsear materiales MREA según versión
    if es_mp3:
        cant_mat = struct.unpack_from(">I", sec_mat, 0x00)[0]
        cursor_mat = 4
        
        for idx_mat in range(cant_mat):
            if cursor_mat + 4 > len(sec_mat):
                break
            
            tamano_mat = struct.unpack_from(">I", sec_mat, cursor_mat)[0]
            cursor_mat += 4
            fin_bloque_mat = cursor_mat + tamano_mat
            atrib_vtx, props_mp3 = parsear_material_mp3(sec_mat, cursor_mat, fin_bloque_mat)
            config_materiales.append((False, atrib_vtx))
            props_mp3["tex_dif"] = procesar_textura_escena(props_mp3["tex_dif"], dir_salida_gltf)
            props_mp3["tex_emissive"] = procesar_textura_escena(props_mp3["tex_emissive"], dir_salida_gltf)
            nombre_mat_unico = f"Mat_{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            props_mp3["nombre"] = nombre_mat_unico
            escena_materiales.append(props_mp3)
            cursor_mat = fin_bloque_mat
    else:
        cant_tex = struct.unpack_from(">I", sec_mat, 0x00)[0]
        ids_tex = struct.unpack_from(f">{cant_tex}I", sec_mat, 0x04)
        hex_tex_local = {idx_tex: f"{id_tex:08x}" for idx_tex, id_tex in enumerate(ids_tex)}
        pos_tabla_mat = 4 + (cant_tex * 4)
        cant_mat = struct.unpack_from(">I", sec_mat, pos_tabla_mat)[0]
        offsets_fin_mat = struct.unpack_from(f">{cant_mat}I", sec_mat, pos_tabla_mat + 4)
        cursor_mat = pos_tabla_mat + 4 + (cant_mat * 4)
        offset_base_mat = cursor_mat
        
        for idx_mat, offset_fin in enumerate(offsets_fin_mat):
            usa_lm, atrib_vtx, indices_t, flags_mat = parsear_material_mrea(sec_mat, cursor_mat, es_mp2)
            config_materiales.append((usa_lm, atrib_vtx))
            props_mat = construir_props_material_mp12(flags_mat, usa_lm, indices_t, hex_tex_local, dir_salida_gltf)
            nombre_mat_unico = f"Mat{id_archivo}{idx_mat}"
            nombres_mat_local[idx_mat] = nombre_mat_unico
            props_mat["nombre"] = nombre_mat_unico
            escena_materiales.append(props_mat)
            cursor_mat = offset_base_mat + offset_fin
    
    idx_seccion = 1
    inicio_dl = 0x40 if es_mp3 else 0x60
    paso_cabecera_malla = 6 if es_mp1 else 7

    # Procesar cada malla y sus subsecciones de geometría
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

        # Rotación Z-up de Metroid Prime -> Y-up estándar
        cant_vtx = len(sec_vtx) // 12
        
        for i in range(cant_vtx):
            x_val, y_val, z_val = struct.unpack_from(">fff", sec_vtx, i * 12)
            escena_vertices.append((x_val, z_val, -y_val))

        # Normales: en MP1 se omiten y en MP2 son int16
        cant_norm = len(sec_norm) // 12 if (not es_mp1 and not es_mp2 and len(sec_norm) % 12 == 0 and len(sec_norm) > 0) else 0
        
        for i in range(cant_norm):
            nx_val, ny_val, nz_val = struct.unpack_from(">fff", sec_norm, i * 12)
            escena_normales.append((nx_val, nz_val, -ny_val))
        
        cant_uv = len(sec_uv) // 8
        
        for i in range(cant_uv):
            u_val, v_val = struct.unpack_from(">ff", sec_uv, i * 8)
            escena_uvs.append((u_val, 1.0 - v_val))
        
        caras_por_mat = {}

        # Procesar cada submalla (superficie) de la malla actual
        for idx_sub in range(cant_submallas):
            if idx_primera_sub + idx_sub >= len(secciones_mrea):
                break
            
            sec_sub = secciones_mrea[idx_primera_sub + idx_sub]
            
            if len(sec_sub) < inicio_dl:
                continue
            
            idx_mat = struct.unpack_from(">I", sec_sub, 0x0C)[0]
            nombre_mat_unico = nombres_mat_local.get(idx_mat, f"Mat{id_archivo}{idx_mat}")
            
            if nombre_mat_unico not in caras_por_mat:
                caras_por_mat[nombre_mat_unico] = []
            
            usa_lm, vtx_attr = config_materiales[idx_mat] if idx_mat < len(config_materiales) else (False, 0x000F)
            stride_val, offsets_attr = obtener_stride_y_offsets_mrea(vtx_attr, usa_lm, es_mp3)
            
            if stride_val == 0 or offsets_attr["pos"] is None:
                continue
            
            pos_dl = inicio_dl
            fin_dl = len(sec_sub)

            # Procesar cada primitiva GX dentro de la submalla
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

                # Leer cada vértice de la primitiva con sus índices
                for _ in range(cant_verts):
                    if pos_dl + stride_val > fin_dl:
                        break
                    
                    raw_v = struct.unpack_from(">H", sec_sub, pos_dl + offsets_attr["pos"])[0]
                    
                    if raw_v >= cant_vtx:
                        pos_dl = fin_dl
                        verts_primitiva = []
                        
                        break
                    
                    v_idx = raw_v + 1 + offset_v
                    n_idx = None
                    
                    if offsets_attr["norm"] is not None and cant_norm > 0:
                        raw_n = struct.unpack_from(">H", sec_sub, pos_dl + offsets_attr["norm"])[0]
                        
                        if raw_n < cant_norm:
                            n_idx = raw_n + 1 + offset_vn
                    
                    t_idx = None
                    
                    if offsets_attr["uv_dif"] is not None and cant_uv > 0:
                        raw_t = struct.unpack_from(">H", sec_sub, pos_dl + offsets_attr["uv_dif"])[0]
                        
                        if raw_t < cant_uv:
                            t_idx = raw_t + 1 + offset_vt
                    
                    verts_primitiva.append((v_idx, t_idx, n_idx))
                    pos_dl += stride_val
                
                triangulos_lista = []
                
                if tipo_primitiva == 0x90:
                    for i in range(0, len(verts_primitiva) - 2, 3):
                        triangulos_lista.append((verts_primitiva[i], verts_primitiva[i + 1], verts_primitiva[i + 2]))
                elif tipo_primitiva == 0x98:
                    for i in range(len(verts_primitiva) - 2):
                        if i % 2 == 0:
                            triangulos_lista.append((verts_primitiva[i], verts_primitiva[i + 1], verts_primitiva[i + 2]))
                        else:
                            triangulos_lista.append((verts_primitiva[i + 1], verts_primitiva[i], verts_primitiva[i + 2]))
                elif tipo_primitiva == 0xA0:
                    for i in range(1, len(verts_primitiva) - 1):
                        triangulos_lista.append((verts_primitiva[0], verts_primitiva[i], verts_primitiva[i + 1]))
                
                caras_por_mat[nombre_mat_unico].extend(triangulos_lista)
        
        escena_grupos.append((f"MREA{id_archivo}_{idx_malla}", caras_por_mat))
        idx_seccion = idx_primera_sub + cant_submallas
    
    return True

# FUNCIÓN PRINCIPAL DE PROCESAMIENTO DEL ARCHIVO TXT GUÍA
# Procesa un archivo TXT guía que describe escenas, carpetas y archivos a convertir
def procesar_archivo_txt(ruta_txt):
    global search_folder, models_folder, textures_folder_name, nombre_escena_actual
    
    search_folder = None
    models_folder = None
    textures_folder_name = "TXTR"
    nombre_escena_actual = None
    
    reiniciar_escena()
    
    with open(ruta_txt, "r", encoding = "utf-8", errors = "replace") as archivo_txt:
        lineas_txt = archivo_txt.readlines()

    # Recorrer cada línea del archivo TXT guía
    for linea_raw in lineas_txt:
        linea_val = linea_raw.strip()
        
        if not linea_val:
            continue
        
        if linea_val.startswith("Search folder:"):
            if nombre_escena_actual is not None:
                finalizar_y_reportar_escena()
                
                reiniciar_escena()
                
                nombre_escena_actual = None
            
            ruta_str = resolver_ruta_windows(linea_val.split("Search folder:", 1)[1])
            search_folder = pathlib.Path(ruta_str)
            
            indexar_carpeta_busqueda(search_folder)
            
            continue
        
        if linea_val.startswith("Models folder:"):
            if nombre_escena_actual is not None:
                finalizar_y_reportar_escena()
                
                reiniciar_escena()
                
                nombre_escena_actual = None
            
            ruta_str = resolver_ruta_windows(linea_val.split("Models folder:", 1)[1])
            models_folder = pathlib.Path(ruta_str)
            
            continue
        
        if linea_val.startswith("Textures folder:"):
            if nombre_escena_actual is not None:
                finalizar_y_reportar_escena()
                
                reiniciar_escena()
                
                nombre_escena_actual = None
            
            textures_folder_name = resolver_ruta_windows(linea_val.split("Textures folder:", 1)[1])
            
            continue
        
        if linea_val.startswith("Name:"):
            if nombre_escena_actual is not None:
                finalizar_y_reportar_escena()
                
                reiniciar_escena()
            
            nombre_escena_actual = linea_val.split("Name:", 1)[1].strip()
            
            continue
        
        linea_upper = linea_val.upper()
        
        if linea_upper.endswith(".CINF") or linea_upper.endswith(".ANCS"):
            continue
        
        if linea_upper.endswith(".CMDL"):
            try:
                ruta_archivo = buscar_archivo_recursivo(linea_val)
                
                if not ruta_archivo or not ruta_archivo.is_file() or not anexar_cmdl_a_escena(ruta_archivo):
                    escena_archivos_fallidos.append(linea_val)
            except Exception:
                escena_archivos_fallidos.append(linea_val)
            
            continue
        
        if linea_upper.endswith(".MREA"):
            try:
                ruta_archivo = buscar_archivo_recursivo(linea_val)
                
                if not ruta_archivo or not ruta_archivo.is_file() or not anexar_mrea_a_escena(ruta_archivo):
                    escena_archivos_fallidos.append(linea_val)
            except Exception:
                escena_archivos_fallidos.append(linea_val)
            
            continue
    
    if nombre_escena_actual is not None:
        finalizar_y_reportar_escena()
        
        reiniciar_escena()
    
    return True

# PUNTO DE PARTIDA
# Bucle principal del programa
while True:
    ruta_entrada = resolver_ruta_windows(input("Enter TXT file directory: "))
    ruta_path = pathlib.Path(ruta_entrada)
    
    if not ruta_path.exists() or not ruta_path.is_file():
        print("Wrong directory\n")
        
        continue
    
    print("-" * 36)
    
    try:
        procesar_archivo_txt(ruta_path)
    except Exception:
        pass
    
    print("-" * 36 + "\n")