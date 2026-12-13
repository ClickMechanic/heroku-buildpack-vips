#include <libheif/heif.h>
#include <stdio.h>
#include <stdlib.h>

/* libvips 8.12.1 heifload reads the file and calls heif_decode_image.
   This driver does that with the shipped libheif entry points. */

int main(int argc, char **argv) {
  if (argc != 2) {
    return 2;
  }
  FILE *f = fopen(argv[1], "rb");
  if (!f) {
    return 2;
  }
  if (fseek(f, 0, SEEK_END) != 0) {
    return 2;
  }
  long len = ftell(f);
  if (len < 0 || fseek(f, 0, SEEK_SET) != 0) {
    return 2;
  }
  void *buf = malloc((size_t) len);
  if (!buf || fread(buf, 1, (size_t) len, f) != (size_t) len) {
    return 2;
  }
  fclose(f);

  struct heif_context *ctx = heif_context_alloc();
  struct heif_error err = heif_context_read_from_memory(ctx, buf, (size_t) len, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "read failed: %s\n", err.message ? err.message : "");
    return 3;
  }

  struct heif_image_handle *handle = NULL;
  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "primary image failed: %s\n", err.message ? err.message : "");
    return 4;
  }

  struct heif_image *img = NULL;
  err = heif_decode_image(handle, &img, heif_colorspace_RGB,
                          heif_chroma_interleaved_RGB, NULL);
  if (img) {
    fprintf(stderr, "decoded %dx%d\n",
            heif_image_get_primary_width(img),
            heif_image_get_primary_height(img));
    heif_image_release(img);
  } else {
    fprintf(stderr, "decode returned no image: %s\n", err.message ? err.message : "");
  }

  heif_image_handle_release(handle);
  heif_context_free(ctx);
  free(buf);

  /* Returning at all means the decoder did not abort on an out-of-bounds
     write. A decoder error that stays inside its buffers is success. */
  return 0;
}
