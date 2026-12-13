#include <libheif/heif.h>
#include <stdio.h>
#include <string.h>

/*
 * Decode one HEIF file the way libvips 8.12.1 does in
 * vips_foreign_load_heif_generate: heif_decode_image() of the primary
 * item as interleaved RGB or RGBA.
 *
 * Exit 0: the library returned an image.
 * Exit 1: the library refused the file with a heif_error (no crash).
 * Exit 2: the file could not be opened or the arguments are wrong.
 * A signal means the decoder aborted or faulted.
 */

static int decode(const char* path, enum heif_chroma chroma) {
  struct heif_context* ctx = heif_context_alloc();
  struct heif_error err = heif_context_read_from_file(ctx, path, NULL);
  if (err.code) {
    fprintf(stderr, "read error %d/%d %s\n", err.code, err.subcode,
            err.message ? err.message : "");
    heif_context_free(ctx);
    return 1;
  }

  struct heif_image_handle* handle = NULL;
  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code) {
    fprintf(stderr, "primary image error %d/%d %s\n", err.code, err.subcode,
            err.message ? err.message : "");
    heif_context_free(ctx);
    return 1;
  }

  struct heif_decoding_options* options = heif_decoding_options_alloc();
  struct heif_image* image = NULL;
  err = heif_decode_image(handle, &image, heif_colorspace_RGB, chroma, options);
  heif_decoding_options_free(options);
  if (err.code) {
    fprintf(stderr, "decode error %d/%d %s\n", err.code, err.subcode,
            err.message ? err.message : "");
    heif_image_handle_release(handle);
    heif_context_free(ctx);
    return 1;
  }

  int width = heif_image_get_width(image, heif_channel_interleaved);
  int height = heif_image_get_height(image, heif_channel_interleaved);
  if (width <= 0 || height <= 0) {
    fprintf(stderr, "decoded image has no interleaved plane\n");
    heif_image_release(image);
    heif_image_handle_release(handle);
    heif_context_free(ctx);
    return 1;
  }

  printf("decoded %dx%d\n", width, height);
  heif_image_release(image);
  heif_image_handle_release(handle);
  heif_context_free(ctx);
  return 0;
}

int main(int argc, char** argv) {
  if (argc != 3) {
    fprintf(stderr, "usage: %s <file.heic> <rgb|rgba>\n", argv[0]);
    return 2;
  }

  enum heif_chroma chroma;
  if (strcmp(argv[2], "rgb") == 0) {
    chroma = heif_chroma_interleaved_RGB;
  } else if (strcmp(argv[2], "rgba") == 0) {
    chroma = heif_chroma_interleaved_RGBA;
  } else {
    fprintf(stderr, "chroma must be rgb or rgba\n");
    return 2;
  }

  return decode(argv[1], chroma);
}
