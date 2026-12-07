import paria from '@/assets/Quesos_de_Altura_Sabor_Andino.png.asset.json';
import gourmet from '@/assets/Quesos_de_Altura_Gourmet.png.asset.json';
import azul from '@/assets/Quesos_de_Altura_con_Sabor_Andino.png.asset.json';
export const cheeses = [
 { id: 'paria', name: 'Queso Paria', tag: 'EL CLÁSICO ANDINO', taste: 'Firme y lleno de carácter', description: 'Pasta prensada, sabor profundo y una corteza cuidada a mano. La tradición del altiplano en cada cuña.', image: paria.url, maturation: '4 a 8 meses', price: 67.5, pairing: 'Papas andinas, pan de campo y vino tinto.', category: 'Tradicional' },
 { id: 'gourmet', name: 'Paria Gourmet', tag: 'SUAVIDAD QUE ENAMORA', taste: 'Suave y cremoso', description: 'Pasta blanda y corteza florida. Porciones de 250 g empacadas al vacío, con textura cremosa y sabor suave.', image: gourmet.url, maturation: '1 a 2 meses', price: 67.5, pairing: 'Nueces, uvas frescas y un vino blanco.', category: 'Suave' },
 { id: 'azul', name: 'Queso Azul de Altura', tag: 'PARA PALADARES CURIOSOS', taste: 'Intenso y ligeramente picante', description: 'Vetas de moho noble, una pasta semiblanda y un carácter inolvidable. Madurado en una cava independiente.', image: azul.url, maturation: '2 a 3 meses', price: 85, pairing: 'Peras, miel, nueces y un vino dulce.', category: 'Intenso' },
];
export const whatsappNumber = '51997988594';
export function enquiryUrl(message: string) { return `https://wa.me/${whatsappNumber}?text=${encodeURIComponent(message)}`; }
export function formatPrice(value: number) { return `S/ ${value.toFixed(2).replace('.', ',')}`; }

/**
 * Conexión con el sistema de la empresa (servidor_web.py del proyecto Python).
 * Los pedidos se registran en la misma base de datos del punto de venta; si el servidor no responde,
 * el formulario ofrece WhatsApp como antes. Para otra dirección, defina VITE_QUESOS_API al compilar.
 */
export const apiBase: string = (import.meta.env['VITE_QUESOS_API'] as string | undefined) ?? 'http://127.0.0.1:8765';
export const portalUrl = `${apiBase}/portal/`;
export type PedidoWeb = { doc: string; nombre: string; telefono: string; email: string; ciudad: string; tipo: string; comentario: string; quesos: string[]; cajas: number };
export type RespuestaPedido = { ok: true; codigo: string; mensaje: string } | { ok: false; error: string; sinConexion: boolean };
export async function enviarPedido(p: PedidoWeb): Promise<RespuestaPedido> {
  const ids = p.quesos.length ? p.quesos : cheeses.map(c => c.id);
  const cajas = Math.min(20, Math.max(1, Math.round(p.cajas) || 1));
  try {
    const r = await fetch(`${apiBase}/api/pedidos`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        cliente: { doc: p.doc.trim(), nombre: p.nombre, telefono: p.telefono, email: p.email, ciudad: p.ciudad },
        items: ids.map(id => ({ producto: id, cantidad: cajas })),
        tipo_pedido: p.tipo, ciudad: p.ciudad, comentario: p.comentario,
      }),
    });
    const data = (await r.json()) as { error?: string; mensaje?: string; pedido?: { codigo: string } };
    if (!r.ok || !data.pedido) return { ok: false, error: data.error ?? 'No se pudo registrar el pedido.', sinConexion: false };
    return { ok: true, codigo: data.pedido.codigo, mensaje: data.mensaje ?? `Pedido ${data.pedido.codigo} registrado.` };
  } catch {
    return { ok: false, error: 'El sistema de pedidos no está disponible en este momento.', sinConexion: true };
  }
}
