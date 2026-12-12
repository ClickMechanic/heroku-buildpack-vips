/* Decode one HEIC through the vendored libheif, which calls libde265.

   This is the same entry libvips uses: read the file, then heif_decode_image.
   The process exit status is the result. A crash is a signal, not a status
   this program returns.
*/
#include <libheif/heif.h>

#include <stdio.h>
#include <stdlib.h>

int main(int argc, char** argv)
{
  FILE* file;
  long size;
  unsigned char* bytes;
  struct heif_context* ctx;
  struct heif_error err;
  struct heif_image_handle* handle = NULL;
  struct heif_image* image = NULL;

  if (argc != 2) {
    fprintf(stderr, "usage: heif_decode_driver <file.heic>\n");
    return 2;
  }

  file = fopen(argv[1], "rb");
  if (!file) {
    perror(argv[1]);
    return 2;
  }
  if (fseek(file, 0, SEEK_END) != 0) {
    perror("fseek");
    return 2;
  }
  size = ftell(file);
  if (size < 0) {
    perror("ftell");
    return 2;
  }
  if (fseek(file, 0, SEEK_SET) != 0) {
    perror("fseek");
    return 2;
  }
  bytes = malloc((size_t) size);
  if (!bytes) {
    fprintf(stderr, "out of memory\n");
    return 2;
  }
  if (fread(bytes, 1, (size_t) size, file) != (size_t) size) {
    perror("fread");
    return 2;
  }
  fclose(file);

  ctx = heif_context_alloc();
  if (!ctx) {
    fprintf(stderr, "heif_context_alloc failed\n");
    return 2;
  }

  err = heif_context_read_from_memory(ctx, bytes, (size_t) size, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "read failed: %s\n", err.message ? err.message : "");
    return 3;
  }

  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "no primary image: %s\n", err.message ? err.message : "");
    return 3;
  }

  err = heif_decode_image(handle, &image, heif_colorspace_undefined, heif_chroma_undefined, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "decode failed: %s\n", err.message ? err.message : "");
    return 4;
  }
  if (!image) {
    fprintf(stderr, "decode returned no image\n");
    return 4;
  }

  fprintf(stderr, "decoded %dx%d\n",
          heif_image_get_primary_width(image),
          heif_image_get_primary_height(image));
  heif_image_release(image);
  heif_image_handle_release(handle);
  heif_context_free(ctx);
  free(bytes);
  return 0;
}
