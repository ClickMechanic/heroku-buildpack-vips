/* Decode one HEIC the way libvips loads HEIC pixels: read the file, then
 * heif_decode_image() into interleaved RGB. Exits with a status on a clean
 * failure. A crash is a failure of the caller.
 */
#include <libheif/heif.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
  struct heif_context *ctx;
  struct heif_error err;
  struct heif_image_handle *handle = NULL;
  struct heif_image *image = NULL;
  int width;
  int height;

  if (argc != 2) {
    fprintf(stderr, "usage: heif_decode_driver <file.heic>\n");
    return 2;
  }

  ctx = heif_context_alloc();
  err = heif_context_read_from_file(ctx, argv[1], NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "read error %d\n", err.code);
    heif_context_free(ctx);
    return 2;
  }

  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "handle error %d\n", err.code);
    heif_context_free(ctx);
    return 2;
  }

  err = heif_decode_image(handle, &image, heif_colorspace_RGB,
                          heif_chroma_interleaved_RGB, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "decode error %d\n", err.code);
    heif_image_handle_release(handle);
    heif_context_free(ctx);
    return 3;
  }

  width = heif_image_get_width(image, heif_channel_interleaved);
  height = heif_image_get_height(image, heif_channel_interleaved);
  printf("decoded %dx%d\n", width, height);

  heif_image_release(image);
  heif_image_handle_release(handle);
  heif_context_free(ctx);
  return width > 0 && height > 0 ? 0 : 4;
}
