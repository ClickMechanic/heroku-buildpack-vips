#include <libheif/heif.h>
#include <stdio.h>
#include <stdlib.h>

/* Decode one HEIC file with the libheif that this buildpack ships.
 * Exit 0 when the process survives decode (an error return is success for
 * the crash test). Exit 2 when the file is rejected before decode. Exit 0
 * and print "decoded <width>" when pixels come back. */
int main(int argc, char** argv) {
  if (argc != 2) {
    fprintf(stderr, "usage: decode_heic <file.heic>\n");
    return 2;
  }
  struct heif_context* ctx = heif_context_alloc();
  struct heif_error err = heif_context_read_from_file(ctx, argv[1], NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "read failed %d/%d %s\n", err.code, err.subcode, err.message);
    return 2;
  }
  struct heif_image_handle* handle = NULL;
  err = heif_context_get_primary_image_handle(ctx, &handle);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "handle failed %d/%d %s\n", err.code, err.subcode, err.message);
    return 2;
  }
  struct heif_image* img = NULL;
  err = heif_decode_image(handle, &img, heif_colorspace_undefined, heif_chroma_undefined, NULL);
  if (err.code != heif_error_Ok) {
    fprintf(stderr, "decode error %d/%d %s\n", err.code, err.subcode, err.message);
    heif_image_handle_release(handle);
    heif_context_free(ctx);
    return 0;
  }
  int width = heif_image_get_primary_width(img);
  int height = heif_image_get_primary_height(img);
  fprintf(stderr, "decoded %d %d\n", width, height);
  heif_image_release(img);
  heif_image_handle_release(handle);
  heif_context_free(ctx);
  return 0;
}
